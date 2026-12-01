import os
import feedparser
import requests
from bs4 import BeautifulSoup

PLURK_RSS_URL = os.environ["PLURK_RSS_URL"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
STATE_FILE = "last_seen.txt"


def get_last_seen():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def save_last_seen(entry_id):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(entry_id)


def parse_plurk_content(html_text):
    """解析 HTML，分離純文字與圖片網址"""
    soup = BeautifulSoup(html_text, "html.parser")

    # 找出所有圖片網址，並排除 Plurk 內建表情符號 (emos)
    images = []
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if src and "://plurk.com" not in src:
            # 確保網址有協定開頭
            if src.startswith("//"):
                src = "https:" + src
            images.append(src)

    # 將 <br> 轉為換行後取得純文字
    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text().strip()

    return text, images


def send_to_discord(author, title, content, link, images):
    # 主卡片設定（Plurk 經典橘紅色 #FF574D）
    main_embed = {
        "title": title[:256],  # Embed 標題上限 256 字
        "url": link,
        "description": content[:4000],  # Embed 內文上限 4096 字
        "color": 0xFF574D,
        "author": {
            "name": author
        },
        "footer": {
            "text": "Plurk 動態通知"
        }
    }

    # 若有附圖，將第一張圖放進主卡片
    if images:
        main_embed["image"] = {"url": images[0]}

    embeds = [main_embed]

    # 若單則噗文有多張圖片，Discord 允許同一個 url 的多張 embed 合併顯示為圖集（最多 4 張）
    for extra_img in images[1:4]:
        embeds.append({
            "url": link,
            "image": {"url": extra_img}
        })

    payload = {"embeds": embeds}
    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=15)
    resp.raise_for_status()


def main():
    feed = feedparser.parse(PLURK_RSS_URL)
    if not feed.entries:
        print("找不到任何噗文或 RSS 無法讀取")
        return

    author = feed.feed.get("title", "Plurk User")
    last_seen = get_last_seen()
    new_entries = []

    for entry in feed.entries:
        entry_id = entry.get("id") or entry.get("link")
        if entry_id == last_seen:
            break
        new_entries.append(entry)

    if not new_entries:
        print("目前沒有新噗文")
        return

    # 第一次執行只發送最新 1 則
    if not last_seen:
        new_entries = new_entries[:1]

    for entry in reversed(new_entries):
        title = entry.get("title", "Plurk 新貼文")
        raw_summary = entry.get("summary", "")
        content, images = parse_plurk_content(raw_summary)
        link = entry.get("link", "")
        send_to_discord(author, title, content, link, images)

    newest_id = new_entries[0].get("id") or new_entries[0].get("link")
    save_last_seen(newest_id)
    print(f"成功轉發 {len(new_entries)} 則新噗文")


if __name__ == "__main__":
    main()
