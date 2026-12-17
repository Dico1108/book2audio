"""Saved quotes: text highlighted in a book, with tags. Stored in one JSON file."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

MAX_QUOTE_CHARS = 5_000
MAX_TAGS = 20
MAX_TAG_CHARS = 40
SORTS = ("date", "book", "tag")


class QuoteStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        if not self._path.exists():
            return []
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _save(self, quotes: list[dict]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(quotes, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)  # atomic: a crash never leaves a half-written file

    @staticmethod
    def clean_tags(tags: list[str]) -> list[str]:
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in tags:
            tag = " ".join(str(raw).split())[:MAX_TAG_CHARS]
            if tag and tag.lower() not in seen:
                seen.add(tag.lower())
                cleaned.append(tag)
        if len(cleaned) > MAX_TAGS:
            raise ValueError(f"A quote can have at most {MAX_TAGS} tags.")
        return cleaned

    def add(self, *, book_stem: str, book_title: str, author: str, chapter_number: int,
            chapter_title: str, text: str, position_seconds: float | None,
            tags: list[str] | None = None, word_start: int | None = None,
            word_end: int | None = None) -> dict:
        text = text.strip()
        if not text:
            raise ValueError("The quote is empty.")
        if len(text) > MAX_QUOTE_CHARS:
            raise ValueError(f"Quotes can be at most {MAX_QUOTE_CHARS:,} characters.")
        quote = {
            "id": uuid.uuid4().hex[:12],
            "book_stem": book_stem,
            "book_title": book_title,
            "author": author,
            "chapter_number": chapter_number,
            "chapter_title": chapter_title,
            "text": text,
            "position_seconds": position_seconds,
            "word_start": word_start,
            "word_end": word_end,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tags": self.clean_tags(tags or []),
        }
        with self._lock:
            quotes = self._load()
            quotes.append(quote)
            self._save(quotes)
        return quote

    def list(self, sort: str = "date") -> list[dict]:
        if sort not in SORTS:
            raise ValueError(f"Sort must be one of: {', '.join(SORTS)}.")
        with self._lock:
            quotes = self._load()
        if sort == "date":
            return sorted(quotes, key=lambda q: q["created"], reverse=True)
        if sort == "book":
            return sorted(quotes, key=lambda q: (
                (q.get("author") or "").lower(),
                (q.get("book_title") or "").lower(),
                q["chapter_number"],
                q["created"],
            ))
        # tag: group by the first tag alphabetically; untagged quotes last
        return sorted(quotes, key=lambda q: (
            0 if q["tags"] else 1,
            min((t.lower() for t in q["tags"]), default=""),
            q["created"],
        ))

    def set_tags(self, quote_id: str, tags: list[str]) -> dict:
        with self._lock:
            quotes = self._load()
            for quote in quotes:
                if quote["id"] == quote_id:
                    quote["tags"] = self.clean_tags(tags)
                    self._save(quotes)
                    return quote
        raise KeyError(quote_id)

    def delete(self, quote_id: str) -> None:
        with self._lock:
            quotes = self._load()
            kept = [q for q in quotes if q["id"] != quote_id]
            if len(kept) == len(quotes):
                raise KeyError(quote_id)
            self._save(kept)
