"""Regex-only cleanup for --no-claude. No API calls, no network."""

from __future__ import annotations

import re
import unicodedata

from .chapters import CHAPTER_MARKER

_PAGE_NUMBER_LINE = re.compile(r"^\s*(page\s*)?(\d{1,4}|[ivxlc]{1,6})\s*$", re.IGNORECASE)
_CHAPTER_LINE = re.compile(
    r"^\s*(chapter|part|prologue|epilogue|introduction|appendix)\b.{0,80}$",
    re.IGNORECASE,
)
_FOOTNOTE_BRACKET = re.compile(r"(?<=[a-zA-Z.,;:!?\"'”’])\[\d{1,3}\]")
_FOOTNOTE_SUPERSCRIPT = re.compile(r"(?<=[a-zA-Z.,;:!?\"'”’])[¹²³⁰-⁹]+")


def clean(text: str) -> str:
    # Ligatures (fi, fl, ...) and other compatibility characters.
    text = unicodedata.normalize("NFKC", text)
    # Words hyphenated across a line break.
    text = re.sub(r"(\w)-[ \t]*\n[ \t]*(\w)", r"\1\2", text)
    kept: list[str] = []
    for line in text.splitlines():
        if _PAGE_NUMBER_LINE.match(line):
            continue
        if _CHAPTER_LINE.match(line) and len(line.strip()) < 90:
            kept.append(CHAPTER_MARKER.format(title=line.strip()))
        else:
            kept.append(line)
    text = "\n".join(kept)
    text = _FOOTNOTE_BRACKET.sub("", text)
    text = _FOOTNOTE_SUPERSCRIPT.sub("", text)
    # Lines inside a paragraph (no sentence end) become spaces; blank lines stay as breaks.
    text = re.sub(r"(?<![.!?:\"”’\n>])[ \t]*\n(?!\n|<<<)", " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
