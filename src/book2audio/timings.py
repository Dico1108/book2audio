"""Match the words the voice spoke to the words on the page, so the reader can follow along.

The voice reads a slightly different text from the page: a chapter title is spoken first, pronunciation
rules change some words, and numbers and abbreviations are spelled out. So matching is done word by word,
and a page word that cannot be found gets the time of the word before it (it is shown, not skipped).
"""

from __future__ import annotations

import re
from typing import Sequence

from .tts import SpokenWord

_NON_WORD = re.compile(r"[\W_]+")
SEARCH_WINDOW = 40  # how far ahead in the spoken words to look for a page word


def _key(text: str) -> str:
    return _NON_WORD.sub("", text.lower())


def align_words(page_words: Sequence[str], spoken: Sequence[SpokenWord]) -> list[tuple[float, float]]:
    """Start and end time (seconds) for each page word, in order."""
    timings: list[tuple[float, float]] = []
    pointer = 0
    last_end = spoken[0].start if spoken else 0.0
    for word in page_words:
        wanted = _key(word)
        if not wanted:  # punctuation only, such as a dash: it takes no time
            timings.append((last_end, last_end))
            continue
        found = None
        for start in range(pointer, min(len(spoken), pointer + SEARCH_WINDOW)):
            joined = ""
            for stop in range(start, min(len(spoken), start + 3)):  # a word can be split into 2-3 tokens
                joined += _key(spoken[stop].text)
                if joined == wanted:
                    found = (start, stop)
                    break
                if not wanted.startswith(joined):
                    break
            if found:
                break
        if found:
            start, stop = found
            timings.append((spoken[start].start, spoken[stop].end))
            last_end = spoken[stop].end
            pointer = stop + 1
        else:
            timings.append((last_end, last_end))
    return timings
