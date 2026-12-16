"""Regex-only cleanup for --no-claude. No API calls, no network."""

from __future__ import annotations

import re
import unicodedata

from .chapters import CHAPTER_MARKER

# Page numbers: "12", "Page 12", or lowercase roman numerals (uppercase "I" is a word, so it is kept).
_PAGE_NUMBER_LINE = re.compile(r"^\s*((?i:page)\s*\d{1,4}|\d{1,4}|[ivxlc]{1,6})\s*$")
# Headings start with a capitalized keyword and have no closing sentence punctuation.
_HEADING_LINE = re.compile(
    r"^\s*(Chapter|Part|Prologue|Epilogue|Introduction|Appendix)\b[^.,;!?]{0,70}$"
)
_SENTENCE_END = tuple(".!?\"”’)")
SHORT_LINE_CHARS = 40  # a line this short is a title or block end, not a wrapped sentence
_FOOTNOTE_BRACKET = re.compile(r"(?<=[a-zA-Z.,;:!?\"'”’])\[\d{1,3}\]")
_FOOTNOTE_SUPERSCRIPT = re.compile(r"(?<=[a-zA-Z.,;:!?\"'”’])[¹²³⁰-⁹]+")


def clean(text: str) -> str:
    # Ligatures (fi, fl, ...) and other compatibility characters.
    text = unicodedata.normalize("NFKC", text)
    # Words hyphenated across a line break.
    text = re.sub(r"(\w)-[ \t]*\n[ \t]*(\w)", r"\1\2", text)
    kept: list[str] = []
    previous = ""  # previous non-page-number line, stripped
    for line in text.splitlines():
        if _PAGE_NUMBER_LINE.match(line):
            continue
        stripped = line.strip()
        # A heading follows a sentence end, a blank line, or a short title line. A keyword in the
        # middle of a wrapped (full-width) sentence, like "part in imperial administration", is
        # not a heading.
        starts_block = (
            previous == ""
            or previous.endswith(_SENTENCE_END)
            or len(previous) < SHORT_LINE_CHARS
        )
        if _HEADING_LINE.match(line) and starts_block:
            kept.append(CHAPTER_MARKER.format(title=stripped))
        else:
            kept.append(line)
        if stripped:
            previous = stripped
    text = "\n".join(kept)
    text = _FOOTNOTE_BRACKET.sub("", text)
    text = _FOOTNOTE_SUPERSCRIPT.sub("", text)
    # Lines inside a paragraph (no sentence end) become spaces; blank lines stay as breaks.
    text = re.sub(r"(?<![.!?:\"”’\n>])[ \t]*\n(?!\n|<<<)", " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
