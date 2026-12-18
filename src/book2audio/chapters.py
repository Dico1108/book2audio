"""Chapter markers and word counting, shared by both cleanup paths."""

from __future__ import annotations

import re

from .models import Chapter

CHAPTER_MARKER = "<<<CHAPTER: {title}>>>"
_MARKER_LINE = re.compile(r"^[ \t]*<<<CHAPTER:[ \t]*(.*?)[ \t]*>>>[ \t]*$", re.MULTILINE)
# Claude may put the book's title and author on one line at the very start: <<<BOOK: Title | Author>>>
_BOOK_LINE = re.compile(r"^[ \t]*<<<BOOK:[ \t]*(.*?)[ \t]*\|[ \t]*(.*?)[ \t]*>>>[ \t]*$", re.MULTILINE)


def strip_markers(text: str) -> str:
    """Remove chapter marker lines (they are not part of the book's words)."""
    return _MARKER_LINE.sub("", text)


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", strip_markers(text)))


def take_book_line(text: str) -> tuple[tuple[str, str] | None, str]:
    """Pull out a <<<BOOK: Title | Author>>> line. Returns ((title, author) or None, text without it)."""
    match = _BOOK_LINE.search(text)
    if not match:
        return None, text
    found = (match.group(1).strip(), match.group(2).strip())
    return (found if any(found) else None), _BOOK_LINE.sub("", text, count=1).lstrip("\n")


def split_chapters(text: str, book_title: str) -> list[Chapter]:
    """Split cleaned text at <<<CHAPTER: ...>>> markers. No markers -> one chapter.

    A marker with no title gets the name "Chapter N", where N counts the marked chapters.
    """
    matches = list(_MARKER_LINE.finditer(text))
    if not matches:
        return [Chapter(title=book_title, text=text.strip())]
    chapters: list[Chapter] = []
    if text[: matches[0].start()].strip():
        chapters.append(Chapter(title="Front matter", text=text[: matches[0].start()].strip()))
    number = 0
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        if body:
            number += 1
            chapters.append(Chapter(title=match.group(1).strip() or f"Chapter {number}", text=body))
    return chapters or [Chapter(title=book_title, text=strip_markers(text).strip())]
