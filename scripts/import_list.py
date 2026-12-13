"""Add books from dictated / typed text lists.

Put .txt files into the lists/ folder. Any format works, even one solid dictated text
"название автор название автор ...". The file name becomes the section
(lists/детективы.txt -> section «детективы»; lists/книги.txt -> no section).
Each file is processed once; if you add text to it later, only the file is re-read
and books already in the list are skipped.

Usage:  GEMINI_API_KEY=... python import_list.py ../lists
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from process import (MODEL, PAUSE, PROMPT, ROOT, SCHEMA, book_id, find_same, http_json,
                     load_books, rating, save_books)

DONE = ROOT / "data" / "lists.json"
CHUNK = 4000  # characters per request (~60–80 books)

LIST_PROMPT = PROMPT.split("Для каждой книги верни:")[1]
LIST_PROMPT = """Ниже — список книг, надиктованный голосом: может быть сплошным текстом
«название автор название автор …», без знаков препинания, с ошибками распознавания речи
в именах и названиях. Раздели его на отдельные книги и исправь ошибки (например «Расс Харис»
→ «Расс Хэррис»). Если автор не назван — определи его сам, если книга известная.
Ничего не пропускай и не добавляй книг, которых нет в тексте.
Текст на краю фрагмента может быть оборван — оборванную книгу пропусти, только если её
совсем нельзя понять.

ТЕКСТ:
{text}

Для каждой книги верни:""" + LIST_PROMPT.replace("{", "{{").replace("}", "}}")


def ask(text, key):
    body = {"contents": [{"parts": [{"text": LIST_PROMPT.format(text=text)}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": SCHEMA,
                                 "temperature": 0.1}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    out = http_json(url, body, timeout=300, headers={"x-goog-api-key": key})
    return json.loads(out["candidates"][0]["content"]["parts"][0]["text"])


def chunks(text):
    """Split at whitespace near CHUNK characters, so no word is cut."""
    while text:
        if len(text) <= CHUNK:
            yield text
            return
        cut = text.rfind("\n", 0, CHUNK)
        if cut < CHUNK // 2:
            cut = text.rfind(" ", 0, CHUNK)
        yield text[:cut]
        text = text[cut:].lstrip()


def main():
    key = os.environ["GEMINI_API_KEY"]
    folder = Path(sys.argv[1])
    done = json.loads(DONE.read_text()) if DONE.exists() else {}
    books = load_books()
    for path in sorted(folder.glob("*.txt")):
        text = path.read_text(encoding="utf-8").strip()
        h = hashlib.sha1(text.encode()).hexdigest()[:16]
        if done.get(path.name) == h:
            continue
        section = None if path.stem.lower() in ("книги", "books", "список") else path.stem
        added = 0
        for part in chunks(text):
            try:
                found = ask(part, key)
            except Exception as e:
                print(f"{path.name}: error {e} (will retry next run)")
                break
            for b in found:
                same = find_same(books, b)
                if same:
                    if section and not books[same].get("section"):
                        books[same]["section"] = section
                    continue
                b["rating"], b["rating_count"] = rating(b)
                bid = book_id(b)
                b.update(id=bid, image="", pins=[], added=None, source="list", section=section)
                books[bid] = b
                added += 1
            save_books(books)
            time.sleep(PAUSE)
        else:
            done[path.name] = h
            DONE.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"{path.name}: {added} new books")
    print(f"Books total: {len(books)}")


if __name__ == "__main__":
    main()
