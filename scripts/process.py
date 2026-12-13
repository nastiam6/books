"""Recognise books on new pins with Gemini, enrich with Open Library, write docs/books.json.

Needs env GEMINI_API_KEY. Pins are glued into numbered collages of BATCH pictures, one
request per collage; at most MAX_REQUESTS a run (free tier: 20 a day), the next daily
run continues where this one stopped.
"""
import base64
import json
import os
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

from fetch_rss import load_pins, save_pins

ROOT = Path(__file__).resolve().parent.parent
BOOKS = ROOT / "docs" / "books.json"
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
PAUSE = float(os.environ.get("PAUSE_SECONDS", "7"))  # free tier: ~10 requests/minute

GENRE_GROUPS = json.loads((ROOT / "docs" / "genres.json").read_text(encoding="utf-8"))
GENRES = [g for subs in GENRE_GROUPS.values() for g in subs]
GENRE_TEXT = "\n".join(f"  {grp}: {', '.join(subs)}" for grp, subs in GENRE_GROUPS.items())

PROMPT = f"""Это пин с доски Pinterest про книги. Определи ВСЕ книги на картинке
(обложки, корешки, титульные листы, списки). Текст пина: «{{text}}».
Если книг нет (просто эстетика, цитата без книги) — верни пустой список.
Для каждой книги верни:
- title: название, как на картинке (обычно по-русски)
- title_original: название на языке оригинала
- author: автор по-русски
- author_original: автор на языке оригинала (латиницей, если оригинал не русский)
- year: год ПЕРВОЙ публикации оригинала (число) или null
- country: страна автора по-русски (например «Великобритания», «США», «Россия»)
- genres: 1–4 самых точных жанра строго из списка (бери конкретные жанры, а не названия групп;
  можно из разных групп, например «Психологический триллер» + «Семейная сага»):
{GENRE_TEXT}
- confidence: high — ТОЛЬКО если и название, и автор прочитаны на картинке/в тексте пина
  или книга однозначно узнаётся по обложке; low — если автор угадан, название прочитано
  неуверенно, или есть несколько книг с таким названием
Не выдумывай книги, которых не видно. Если автора не видно и ты не уверен —
author: «?», confidence: low."""

SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "title": {"type": "STRING"},
            "title_original": {"type": "STRING"},
            "author": {"type": "STRING"},
            "author_original": {"type": "STRING"},
            "year": {"type": "INTEGER", "nullable": True},
            "country": {"type": "STRING"},
            "genres": {"type": "ARRAY", "items": {"type": "STRING", "enum": GENRES}},
            "confidence": {"type": "STRING", "enum": ["high", "low"]},
        },
        "required": ["title", "title_original", "author", "author_original", "year", "country",
                     "genres", "confidence"],
    },
}


def http_json(url, body=None, timeout=60, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": "books-app/1.0", "Content-Type": "application/json", **(headers or {})})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def gemini(img, mime, prompt, schema, key):
    body = {
        "contents": [{"parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(img).decode()}},
        ]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema,
                             "temperature": 0.1},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    out = http_json(url, body, timeout=180, headers={"x-goog-api-key": key})
    return json.loads(out["candidates"][0]["content"]["parts"][0]["text"])


def recognise(pin, key):
    req = urllib.request.Request(pin["image"], headers={"User-Agent": "Mozilla/5.0"})
    img = urllib.request.urlopen(req, timeout=30).read()
    return gemini(img, "image/jpeg", PROMPT.format(text=pin.get("text", "")[:1500]), SCHEMA, key)


def load_books():
    return {b["id"]: b for b in json.loads(BOOKS.read_text(encoding="utf-8"))} if BOOKS.exists() else {}


def save_books(books):
    BOOKS.parent.mkdir(parents=True, exist_ok=True)
    BOOKS.write_text(json.dumps(list(books.values()), ensure_ascii=False, indent=1), encoding="utf-8")


def rating(book):
    """Average rating (1–5) from Open Library, searching by original title + author."""
    title = book.get("title_original") or book["title"]
    author = book.get("author_original") or book["author"]
    q = urllib.parse.urlencode({"title": title, "author": author, "limit": 1,
                                "fields": "ratings_average,ratings_count,first_publish_year"})
    try:
        docs = http_json(f"https://openlibrary.org/search.json?{q}", timeout=30).get("docs", [])
    except Exception:
        return None, 0
    if not docs or not docs[0].get("ratings_average") or docs[0].get("ratings_count", 0) < 5:
        return None, 0  # a rating from 1–4 votes says nothing
    return round(docs[0]["ratings_average"], 2), docs[0].get("ratings_count", 0)


def title_key(book):
    """Main title without subtitle, for catching the same book recognised with another author."""
    t = re.split(r"[.:«(]", book["title"].lower().replace("ё", "е"))[0]
    return re.sub(r"\W+", "", t)


def find_same(books, book):
    """Existing id of the same book: by author+title, or by the same main title."""
    bid = book_id(book)
    if bid in books:
        return bid
    tk = title_key(book)
    if len(tk) >= 6:
        for k, b in books.items():
            if title_key(b) == tk:
                return k
    return None


def book_id(book):
    s = f"{book.get('author_original') or book['author']}|{book.get('title_original') or book['title']}"
    s = unicodedata.normalize("NFKD", s.lower())
    return re.sub(r"[^\w|]+", "", s)


BATCH_PROMPT = """Это коллаж из {n} пинов с доски Pinterest про книги, каждый пин подписан
крупным номером в красном квадрате в левом верхнем углу. Тексты пинов:
{texts}

Определи ВСЕ книги на каждом пине (обложки, корешки, титульные листы, списки).
Если на пине нет книги (эстетика, цитата без книги) — ничего для него не возвращай.
Используй текст пина, чтобы точнее узнать книгу.
Для каждой книги верни:""" + PROMPT.split("Для каждой книги верни:")[1].replace("{", "{{").replace("}", "}}") + """
- pin: номер пина на коллаже, где эта книга"""

BATCH_SCHEMA = json.loads(json.dumps(SCHEMA))
BATCH_SCHEMA["items"]["properties"]["pin"] = {"type": "INTEGER"}
BATCH_SCHEMA["items"]["required"] = BATCH_SCHEMA["items"]["required"] + ["pin"]

BATCH = int(os.environ.get("BATCH", "12"))           # pins per request
MAX_REQUESTS = int(os.environ.get("MAX_REQUESTS", "18"))  # free tier: 20 requests a day


def collage(batch):
    """Glue pin pictures into one numbered grid (4 columns), so one request handles many pins."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    cw, ch, cols = 400, 560, 4
    rows = (len(batch) + cols - 1) // cols
    out = Image.new("RGB", (cw * cols, ch * rows), "white")
    draw = ImageDraw.Draw(out)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 44)
    except OSError:
        font = ImageFont.load_default()
    for n, (_, pin) in enumerate(batch):
        req = urllib.request.Request(pin["image"], headers={"User-Agent": "Mozilla/5.0"})
        im = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=30).read())).convert("RGB")
        im.thumbnail((cw - 8, ch - 8))
        x, y = (n % cols) * cw, (n // cols) * ch
        out.paste(im, (x + (cw - im.width) // 2, y + (ch - im.height) // 2))
        draw.rectangle((x, y, x + 64, y + 58), fill="#d00000")
        draw.text((x + 8, y + 4), str(n + 1), fill="white", font=font)
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def main():
    key = os.environ["GEMINI_API_KEY"]
    pins = load_pins()
    books = load_books()
    todo = [(k, p) for k, p in pins.items() if p["status"] in ("new", "error")]
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)][:MAX_REQUESTS]
    for i, batch in enumerate(batches, 1):
        texts = "\n".join(f"{n}. {p.get('text', '')[:300].strip() or '(без текста)'}"
                           for n, (_, p) in enumerate(batch, 1))
        try:
            img = collage(batch)
            found = gemini(img, "image/jpeg", BATCH_PROMPT.format(n=len(batch), texts=texts),
                           BATCH_SCHEMA, key)
        except Exception as e:
            print(f"[{i}/{len(batches)}] error {e}")
            if "429" in str(e):
                print("Daily Gemini limit reached, continuing tomorrow.")
                break
            time.sleep(PAUSE)
            continue
        for _, pin in batch:
            pin["status"] = "done"
            pin["books"] = []
        for b in found:
            n = b.pop("pin", 0)
            if not 1 <= n <= len(batch):
                continue
            pin = batch[n - 1][1]
            bid = find_same(books, b) or book_id(b)
            pin["books"].append(bid)
            if bid in books:  # same book on several pins / already from a screenshot
                old = books[bid]
                old["pins"] = sorted(set(old.get("pins", []) + [pin["link"]]))
                if not old.get("image") or old["image"].startswith("covers/"):
                    old["image"] = pin["image"]  # prefer the real pin picture
                continue
            b["rating"], b["rating_count"] = rating(b)
            b.update(id=bid, image=pin["image"], pins=[pin["link"]], added=pin.get("added"))
            books[bid] = b
        print(f"[{i}/{len(batches)}] {len(batch)} pins -> {len(found)} books")
        save_pins(pins)
        save_books(books)
        time.sleep(PAUSE)
    left = sum(p["status"] != "done" for p in pins.values())
    print(f"Books: {len(books)}, pins left to process: {left}")


if __name__ == "__main__":
    main()
