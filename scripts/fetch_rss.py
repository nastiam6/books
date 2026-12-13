"""Add new pins from the board's RSS feed (last ~25 pins) to data/pins.json."""
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

FEEDS = [
    "https://www.pinterest.com/nastiamih/%D0%BA%D0%BD%D0%B8%D0%B3%D0%B8.rss",  # main board «книги»
    "https://www.pinterest.com/nastiamih6/knigi.rss",  # second account, used to transfer old pins
]
PINS = Path(__file__).resolve().parent.parent / "data" / "pins.json"


def load_pins():
    return json.loads(PINS.read_text(encoding="utf-8")) if PINS.exists() else {}


def save_pins(pins):
    PINS.parent.mkdir(parents=True, exist_ok=True)
    PINS.write_text(json.dumps(pins, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    pins = load_pins()
    added = 0
    for feed in FEEDS:
        added += read_feed(feed, pins)
    save_pins(pins)
    print(f"RSS: added {added} new pins, total {len(pins)}")


def read_feed(feed, pins):
    req = urllib.request.Request(feed, headers={"User-Agent": "Mozilla/5.0"})
    root = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
    added = 0
    for item in root.iter("item"):
        link = item.findtext("link") or ""
        desc = item.findtext("description") or ""
        img = re.search(r'<img src="([^"]+)"', desc)
        if not img or not img.group(1):
            continue
        image = re.sub(r"/\d+x/", "/736x/", img.group(1))  # bigger version
        key = link.rstrip("/").split("/")[-1] or image
        if key in pins:
            continue
        text = re.sub(r"<[^>]+>", " ", desc).strip()
        pins[key] = {
            "link": link,
            "image": image,
            "text": (item.findtext("title") or "").strip() or text,
            "added": item.findtext("pubDate"),
            "status": "new",
        }
        added += 1
    return added


if __name__ == "__main__":
    main()
