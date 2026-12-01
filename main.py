import json
import os
import feedparser
import requests
from bs4 import BeautifulSoup

PLURK_RSS_URL = os.environ["PLURK_RSS_URL"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
STATE_FILE = "state.json"
TRACK_POST_LIMIT = 5  # 每次檢查最新幾則貼文的底下留言


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"posts": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def parse_html(html_text):
    """分離純文字與圖片網址（排除表符）"""
    soup = BeautifulSoup(html_text, "html.parser")
    images = []
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if src and "://plurk.com" not in src:
            if src.startswith("//"):
                src = "https:" + src
            images.append(src)

    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text().strip()
    return text, images


def send_embed(author, title, content, link, images, color=0xFF574D, footer="Plurk 動態通知"):
    main_embed = {
        "title": title[:256],
        "url": link,
        "description": content[:4000] if content else "（無文字內容）",
        "color": color,
        "author": {"name": author},
        "footer": {"text": footer}
    }
    if images:
        main_embed["image"] = {"url": images}

    embeds = [main_embed]
    for extra_img in images[1:4]:
        embeds.append({"url": link, "image": {"url": extra_img}})

    resp = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": embeds}, timeout=15)
    resp.raise_for_status()


def get_plurk_responses(plurk_base36_id):
    """透過 Plurk 公開 API 取得貼文留言（含瀏覽器標頭與防呆）"""
    try:
        plurk_id = int(plurk_base36_id, 36)
    except ValueError:
        print(f"略過無效的貼文代碼: {plurk_base36_id}")
        return [], {}

    url = "https://plurk.com"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Referer": f"https://plurk.com{plurk_base36_id}",
        "X-Requested-With": "XMLHttpRequest"
    }

    try:
        resp = requests.post(
            url,
            data={"plurk_id": plurk_id, "from_response": 0},
            headers=headers,
            timeout=15
        )
        if resp.status_code != 200 or not resp.text.strip():
            print(f"取得留言失敗 ({plurk_base36_id})，狀態碼: {resp.status_code}")
            return [], {}

        data = resp.json()
        return data.get("responses", []), data.get("friends", {})
    except Exception as e:
        print(f"解析留言時發生錯誤 ({plurk_base36_id}): {e}")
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

    # 只檢查最新的幾則貼文，由舊到新處理
    recent_entries = list(reversed(feed.entries[:TRACK_POST_LIMIT]))

    for entry in recent_entries:
        link = entry.get("link", "")
        base36_id = link.rstrip("/").split("/")[-1]
        if not base36_id:
            continue

        # 1. 檢查是否為新的主貼文
        if base36_id not in posts_state:
            posts_state[base36_id] = {"last_resp_id": 0}
            # 第一次執行時只通知最新 1 則主貼文，其餘靜默建檔避免洗版
            if not is_first_run or entry == recent_entries[-1]:
                title = entry.get("title", "Plurk 新貼文")
                content, images = parse_html(entry.get("summary", ""))
                send_embed(author, title, content, link, images, color=0xFF574D, footer="Plurk 新貼文")

        # 2. 抓取該貼文底下的留言
        responses, users = get_plurk_responses(base36_id)
        last_resp_id = posts_state[base36_id]["last_resp_id"]

        if is_first_run:
            # 第一次執行時，直接把目前最新留言 ID 記起來，不洗版發送舊留言
            if responses:
                posts_state[base36_id]["last_resp_id"] = responses[-1]["id"]
            continue

        for r in responses:
            resp_id = r["id"]
            if resp_id > last_resp_id:
                user_info = users.get(str(r["user_id"]), {})
                commenter = user_info.get("display_name") or user_info.get("nick_name") or "路人"
                raw_html = r.get("content", "")
                content, images = parse_html(raw_html)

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

    # 只保留最近 20 筆紀錄，避免 state.json 無限膨脹
    if len(posts_state) > 20:
        keys_to_keep = list(posts_state.keys())[-20:]
        state["posts"] = {k: posts_state[k] for k in keys_to_keep}

    save_state(state)
    print("檢查完成")


if __name__ == "__main__":
    main()
