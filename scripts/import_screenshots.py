"""Recognise books on screenshots of the Pinterest board (for the old pins RSS can't reach).

Usage:  GEMINI_API_KEY=... python import_screenshots.py ../screenshots
Put screenshots of a board section into a sub-folder with the section's name
(screenshots/психология/...) to keep the section as a filter in the app.
Each screenshot is processed once (remembered in data/screenshots.json); books found
are merged into docs/books.json, their covers are cut out into docs/covers/.
Overlapping screenshots are fine: the same book is stored once.
"""
import copy
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path

from PIL import Image

from process import (BOOKS, PAUSE, PROMPT, ROOT, SCHEMA, book_id, find_same, gemini, load_books,
                     rating, save_books)

DONE = ROOT / "data" / "screenshots.json"
COVERS = BOOKS.parent / "covers"

SHOT_PROMPT = PROMPT.format(text="(скриншот доски: много пинов сразу)") + """
Это скриншот сетки пинов. Пропускай пины, обрезанные верхним или нижним краем скриншота
так, что обложка видна не целиком, — они будут целиком на соседнем скриншоте.
Не учитывай интерфейс Pinterest и браузера.
Для каждой книги дай box_2d — рамку её пина/обложки [ymin, xmin, ymax, xmax] в долях 0–1000."""

SHOT_SCHEMA = copy.deepcopy(SCHEMA)
SHOT_SCHEMA["items"]["properties"]["box_2d"] = {"type": "ARRAY", "items": {"type": "INTEGER"}}
SHOT_SCHEMA["items"]["required"] = SHOT_SCHEMA["items"]["required"] + ["box_2d"]


def main():
    key = os.environ["GEMINI_API_KEY"]
    folder = Path(sys.argv[1])
    done = json.loads(DONE.read_text()) if DONE.exists() else {}
    books = load_books()
    COVERS.mkdir(parents=True, exist_ok=True)
    # screenshots may be grouped in sub-folders named after the board section, e.g. screenshots/психология/
    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
    for i, path in enumerate(files, 1):
        raw = path.read_bytes()
        h = hashlib.sha1(raw).hexdigest()[:16]
        if h in done:
            continue
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        try:
            found = gemini(buf.getvalue(), "image/jpeg", SHOT_PROMPT, SHOT_SCHEMA, key)
        except Exception as e:
            print(f"[{i}/{len(files)}] {path.name}: error {e} (will retry next run)")
            time.sleep(PAUSE)
            continue
        section = path.parent.name if path.parent != folder else None
        new = 0
        for b in found:
            box = b.pop("box_2d", None)
            same = find_same(books, b)
            if same:
                if same in books and books[same].get("confidence") == "low" and b["confidence"] == "high":
                    keep = {k: books[same].get(k) for k in ("image", "pins", "added", "source", "section")}
                    b["rating"], b["rating_count"] = rating(b)
                    books.pop(same)
                    books[book_id(b)] = {**b, **keep, "id": book_id(b)}
                    same = book_id(b)
                if section and not books[same].get("section"):
                    books[same]["section"] = section
                continue
            bid = book_id(b)
            cover = ""
            if box and len(box) == 4:
                y0, x0, y1, x1 = (v / 1000 for v in box)
                W, H = im.size
                crop = im.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
                if crop.width > 20 and crop.height > 20:
                    cover = f"covers/{hashlib.sha1(bid.encode()).hexdigest()[:12]}.jpg"
                    crop.save(BOOKS.parent / cover, "JPEG", quality=85)
            b["rating"], b["rating_count"] = rating(b)
            b.update(id=bid, image=cover, pins=[], added=None, source="screenshot",
                     section=section)
            books[bid] = b
            new += 1
        done[h] = path.name
        DONE.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        save_books(books)
        print(f"[{i}/{len(files)}] {path.name}: {len(found)} books, {new} new")
        time.sleep(PAUSE)
    print(f"Books total: {len(books)}")


if __name__ == "__main__":
    main()
