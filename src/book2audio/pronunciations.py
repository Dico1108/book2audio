"""Spoken-form replacements from pronunciations.txt (for names and odd terms)."""

from __future__ import annotations

import re
from pathlib import Path


def load_pronunciations(path: Path) -> list[tuple[re.Pattern[str], str]]:
    """Read lines like `Hermione = Her-my-oh-nee`. Blank lines and lines starting with # are ignored.

    Matching is whole-word and case-insensitive. Longer words are applied first.
    """
    if not path.exists():
        return []
    entries: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        word, spoken = (part.strip() for part in line.split("=", 1))
        if word and spoken:
            entries.append((word, spoken))
    entries.sort(key=lambda e: len(e[0]), reverse=True)
    return [
        (re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE), spoken)
        for word, spoken in entries
    ]


def apply_pronunciations(text: str, rules: list[tuple[re.Pattern[str], str]]) -> str:
    for pattern, spoken in rules:
        text = pattern.sub(spoken, text)
    return text
