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


def clean_html(html_text):
    soup = BeautifulSoup(html_text, "html.parser")
    return soup.get_text(separator="\n").strip()


def send_to_discord(title, content, link):
    # Discord 單則訊息上限為 2000 字元，預留空間避免超過上限
    text = f"**{title}**\n{content[:1500]}\n\n🔗 {link}"
    resp = requests.post(DISCORD_WEBHOOK_URL, json={"content": text}, timeout=15)
    resp.raise_for_status()


def main():
    feed = feedparser.parse(PLURK_RSS_URL)
    if not feed.entries:
        print("找不到任何噗文或 RSS 無法讀取")
        return

    last_seen = get_last_seen()
    new_entries = []

    # RSS 預設由新到舊排列，收集所有比 last_seen 還新的貼文
    for entry in feed.entries:
        entry_id = entry.get("id") or entry.get("link")
        if entry_id == last_seen:
            break
        new_entries.append(entry)

    if not new_entries:
        print("目前沒有新噗文")
        return

    # 第一次執行時，只發送最新 1 則，避免洗版
    if not last_seen:
        new_entries = new_entries[:1]

    # 反轉順序，由舊到新依序發送到 Discord
    for entry in reversed(new_entries):
        title = entry.get("title", "Plurk 新貼文")
        raw_summary = entry.get("summary", "")
        content = clean_html(raw_summary)
        link = entry.get("link", "")
        send_to_discord(title, content, link)

    # 更新最新一則的 ID
    newest_id = new_entries[0].get("id") or new_entries[0].get("link")
    save_last_seen(newest_id)
    print(f"成功轉發 {len(new_entries)} 則新噗文")


if __name__ == "__main__":
    main()
