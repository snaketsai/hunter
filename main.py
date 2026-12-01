import calendar
from datetime import datetime, timezone
import json
import os
import re
import time
import feedparser
import requests
from bs4 import BeautifulSoup

PLURK_RSS_URL = os.environ["PLURK_RSS_URL"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
STATE_FILE = "state.json"

TRACK_POST_LIMIT = 5   # 檢查最近幾則貼文的留言
MAX_AGE_HOURS = 24     # 只抓取最近 24 小時內的貼文與留言，超過此時間的舊文一律略過

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"
}


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"posts": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def is_recent_timestamp(ts_seconds, max_hours=MAX_AGE_HOURS):
    """檢查 Unix 時間戳記是否在指定小時數內"""
    if not ts_seconds:
        return True
    now_ts = datetime.now(timezone.utc).timestamp()
    return (now_ts - ts_seconds) <= (max_hours * 3600)


def parse_entry_timestamp(entry):
    """取得 RSS 貼文的發布時間（Unix timestamp）"""
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        return calendar.timegm(parsed)
    return None


def parse_plurk_date_to_ts(date_str):
    """解析 Plurk 留言的 posted 字串（例如 'Tue, 01 Dec 2026 12:30:00 GMT'）"""
    if not date_str:
        return None
    try:
        dt = datetime.strptime(date_str, "%a, %d %b %Y %H:%M:%S %Z")
        return dt.replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def parse_html(html_text):
    """分離純文字與圖片網址（排除 Plurk 內建表符）"""
    soup = BeautifulSoup(html_text, "html.parser")
    images = []
    for img in soup.find_all("img"):
        src = img.get("src", "").strip()
        if src and "://plurk.com" not in src:
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith("http://") or src.startswith("https://"):
                images.append(src)

    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text().strip()
    return text, images


def send_embed(author, title, content, link, images, color=0xFF574D, footer="Plurk 動態通知"):
    safe_title = (title or "Plurk 動態").strip()[:250] or "Plurk 動態"
    safe_content = (content or "（無文字內容）").strip()[:4000]

    main_embed = {
        "title": safe_title,
        "url": link,
        "description": safe_content,
        "color": color,
        "author": {"name": (author or "Plurk User")[:250]},
        "footer": {"text": footer}
    }

    if images:
        main_embed["image"] = {"url": images}

    embeds = [main_embed]
    for extra_img in images[1:4]:
        embeds.append({"url": link, "image": {"url": extra_img}})

    for _ in range(3):
        resp = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": embeds}, timeout=15)
        if resp.status_code == 429:
            retry_after = float(resp.json().get("retry_after", 5))
            print(f"觸發 Discord 限流 (429)，等待 {retry_after} 秒後重試...")
            time.sleep(retry_after + 0.5)
            continue
        if not resp.ok:
            print(f"Discord 拒絕請求 ({resp.status_code}): {resp.text}")
            resp.raise_for_status()
        time.sleep(2)
        return

    raise RuntimeError("連續觸發 Discord 429 速率限制，發送失敗")


def get_plurk_responses(plurk_base36_id):
    """從公開貼文網頁原始碼擷取留言資料"""
    url = f"https://plurk.com{plurk_base36_id}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"無法讀取貼文頁面 ({plurk_base36_id})，狀態碼: {resp.status_code}")
            return [], {}

        html = resp.text
        resp_match = re.search(r"RESPONSES\s*=\s*(\[.*?\]);\s*\n", html, re.DOTALL)
        users_match = re.search(r"USERS\s*=\s*(\{.*?\});\s*\n", html, re.DOTALL)

        responses = json.loads(resp_match.group(1)) if resp_match else []
        users = json.loads(users_match.group(1)) if users_match else {}
        return responses, users
    except Exception as e:
        print(f"解析貼文留言時發生錯誤 ({plurk_base36_id}): {e}")
        return [], {}


def main():
    feed = feedparser.parse(PLURK_RSS_URL)
    if not feed.entries:
        print("找不到任何噗文或 RSS 無法讀取")
        return

    author = feed.feed.get("title", "Plurk User")
    state = load_state()
    posts_state = state.setdefault("posts", {})
    is_first_run = len(posts_state) == 0

    # 依發文時間由舊到新排序，確保順序正確
    sorted_entries = sorted(
        feed.entries,
        key=lambda e: parse_entry_timestamp(e) or 0
    )[-TRACK_POST_LIMIT:]

    for entry in sorted_entries:
        link = entry.get("link", "")
        base36_id = link.rstrip("/").split("/")[-1]
        if not base36_id:
            continue

        post_ts = parse_entry_timestamp(entry)
        post_is_recent = is_recent_timestamp(post_ts, MAX_AGE_HOURS)

        # 1. 檢查新主貼文（必須沒看過 且 在 24 小時內發布）
        if base36_id not in posts_state:
            posts_state[base36_id] = {"last_resp_id": 0}
            if post_is_recent and (not is_first_run or entry == sorted_entries[-1]):
                title = entry.get("title", "Plurk 新貼文")
                content, images = parse_html(entry.get("summary", ""))
                send_embed(author, title, content, link, images, color=0xFF574D, footer="Plurk 新貼文")

        # 2. 檢查貼文底下的新留言
        responses, users = get_plurk_responses(base36_id)
        last_resp_id = posts_state[base36_id]["last_resp_id"]

        if is_first_run:
            if responses:
                posts_state[base36_id]["last_resp_id"] = responses[-1]["id"]
            continue

        for r in responses:
            resp_id = r["id"]
            if resp_id > last_resp_id:
                resp_ts = parse_plurk_date_to_ts(r.get("posted", ""))
                # 只有最近 24 小時內的新留言才轉發，舊留言直接更新 ID 略過
                if is_recent_timestamp(resp_ts, MAX_AGE_HOURS):
                    user_info = users.get(str(r["user_id"]), {})
                    commenter = user_info.get("display_name") or user_info.get("nick_name") or "路人"
                    content, images = parse_html(r.get("content", ""))

                    send_embed(
                        author=f"{commenter} 回覆了貼文",
                        title=f"💬 回覆：{entry.get('title', '原貼文')[:50]}",
                        content=content,
                        link=link,
                        images=images,
                        color=0x3B99FC,
                        footer="Plurk 新留言通知"
                    )
                posts_state[base36_id]["last_resp_id"] = resp_id

    # 擴大保留至最近 50 筆貼文紀錄，降低舊文重複判斷機率
    if len(posts_state) > 50:
        keys_to_keep = list(posts_state.keys())[-50:]
        state["posts"] = {k: posts_state[k] for k in keys_to_keep}

    save_state(state)
    print("檢查完成")


if __name__ == "__main__":
    main()
