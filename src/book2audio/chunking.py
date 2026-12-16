"""Split text into Claude-sized chunks without cutting sentences in half."""

from __future__ import annotations

import re

# ~45K tokens at ~4 chars/token: far below the 100K-token request budget.
MAX_CHUNK_CHARS = 180_000

_SENTENCE_END = re.compile(r"[.!?…][\"'\)\]”’»]*\s*$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")


def ends_sentence(text: str) -> bool:
    """True if the text stops at a sentence boundary (or is empty)."""
    stripped = text.rstrip()
    return not stripped or bool(_SENTENCE_END.search(stripped))


def _split_long(text: str, max_chars: int) -> list[str]:
    """Break one oversized unit into pieces of at most max_chars, at sentence ends if possible."""
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_SPLIT.split(text):
        while len(sentence) > max_chars:  # a single sentence bigger than the limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:max_chars])
            sentence = sentence[max_chars:]
        if current and len(current) + len(sentence) + 1 > max_chars:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip() if current else sentence
    if current:
        pieces.append(current)
    return pieces


def chunk_units(units: list[str], max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Group units (pages, or paragraphs for TXT) into chunks.

    Each chunk is joined with blank lines. A chunk boundary is placed only after a unit that
    ends a sentence, so no sentence is split between two requests. Units larger than
    max_chars are first split at sentence ends.
    """
    flat: list[str] = []
    for unit in units:
        if not unit.strip():
            continue
        flat.extend(_split_long(unit, max_chars) if len(unit) > max_chars else [unit])

    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for unit in flat:
        while current and size + len(unit) > max_chars:
            carry: list[str] = []
            # Move trailing units that do not end a sentence into the next chunk.
            while len(current) > 1 and not ends_sentence(current[-1]):
                carry.insert(0, current.pop())
            chunks.append(current)
            current = carry
            size = sum(len(u) for u in current)
        current.append(unit)
        size += len(unit)
    if current:
        chunks.append(current)
    return ["\n\n".join(chunk) for chunk in chunks]


def estimate_tokens(text: str) -> int:
    """Rough token estimate (about 4 characters per token)."""
    return max(1, len(text) // 4)
