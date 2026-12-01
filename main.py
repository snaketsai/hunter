import json
import os
import re
import feedparser
import requests
from bs4 import BeautifulSoup

PLURK_RSS_URL = os.environ["PLURK_RSS_URL"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
STATE_FILE = "state.json"
TRACK_POST_LIMIT = 5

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


def parse_html(html_text):
    """分離純文字與合法圖片網址（排除表符）"""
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

    # 修正：必須取 images[0]（字串），不能直接塞整個 list
    if images:
        main_embed["image"] = {"url": images[0]}

    embeds = [main_embed]
    for extra_img in images[1:4]:
        embeds.append({"url": link, "image": {"url": extra_img}})

    resp = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": embeds}, timeout=15)
    if not resp.ok:
        print(f"Discord 拒絕請求 ({resp.status_code}): {resp.text}")
        resp.raise_for_status()


def get_plurk_responses(plurk_base36_id):
    """直接解析公開貼文網頁原始碼中的 RESPONSES 資料，避開 API 限制"""
    url = f"https://plurk.com{plurk_base36_id}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            print(f"無法讀取貼文頁面 ({plurk_base36_id})，狀態碼: {resp.status_code}")
            return [], {}

        html = resp.text
        # 從頁面 script 中擷取 RESPONSES = [...] 與 USERS = {...}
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

    recent_entries = list(reversed(feed.entries[:TRACK_POST_LIMIT]))

    for entry in recent_entries:
        link = entry.get("link", "")
        base36_id = link.rstrip("/").split("/")[-1]
        if not base36_id:
            continue

        # 1. 檢查是否為新的主貼文
        if base36_id not in posts_state:
            posts_state[base36_id] = {"last_resp_id": 0}
            if not is_first_run or entry == recent_entries[-1]:
                title = entry.get("title", "Plurk 新貼文")
                content, images = parse_html(entry.get("summary", ""))
                send_embed(author, title, content, link, images, color=0xFF574D, footer="Plurk 新貼文")

        # 2. 抓取該貼文底下的留言
        responses, users = get_plurk_responses(base36_id)
        last_resp_id = posts_state[base36_id]["last_resp_id"]

        if is_first_run:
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

    if len(posts_state) > 20:
        keys_to_keep = list(posts_state.keys())[-20:]
        state["posts"] = {k: posts_state[k] for k in keys_to_keep}

    save_state(state)
    print("檢查完成")


if __name__ == "__main__":
    main()
