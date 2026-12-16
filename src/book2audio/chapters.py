"""Chapter markers and word counting, shared by both cleanup paths."""

from __future__ import annotations

import re

from .models import Chapter

CHAPTER_MARKER = "<<<CHAPTER: {title}>>>"
_MARKER_LINE = re.compile(r"^[ \t]*<<<CHAPTER:\s*(.+?)\s*>>>[ \t]*$", re.MULTILINE)


def strip_markers(text: str) -> str:
    """Remove chapter marker lines (they are not part of the book's words)."""
    return _MARKER_LINE.sub("", text)


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", strip_markers(text)))


def split_chapters(text: str, book_title: str) -> list[Chapter]:
    """Split cleaned text at <<<CHAPTER: ...>>> markers. No markers -> one chapter."""
    matches = list(_MARKER_LINE.finditer(text))
    if not matches:
        return [Chapter(title=book_title, text=text.strip())]
    chapters: list[Chapter] = []
    if text[: matches[0].start()].strip():
        chapters.append(Chapter(title="Front matter", text=text[: matches[0].start()].strip()))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        if body:
            chapters.append(Chapter(title=match.group(1).strip(), text=body))
    return chapters or [Chapter(title=book_title, text=strip_markers(text).strip())]
