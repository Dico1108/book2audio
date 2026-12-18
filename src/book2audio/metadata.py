"""Book details for the audio files: found in the book, then from book.yaml, then from the command line."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import Book

FIELDS = ("title", "author", "narrator", "year", "description", "genre")
BOOK_YAML = "book.yaml"


@dataclass(frozen=True)
class BookMetadata:
    title: str
    author: str = ""
    narrator: str = ""
    year: str = ""
    description: str = ""
    genre: str = ""


def narrator_for_voice(voice: str) -> str:
    return f"Kokoro – {voice}"


def load_book_yaml(path: Path) -> dict[str, str]:
    """Values from a book.yaml next to the input file. Missing file -> nothing."""
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Could not read {path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold 'key: value' lines, e.g. title: My Book")
    unknown = sorted(set(data) - set(FIELDS))
    if unknown:
        raise ValueError(f"{path}: unknown field(s) {', '.join(unknown)}. Use: {', '.join(FIELDS)}")
    return {key: "" if value is None else str(value).strip() for key, value in data.items()}


def resolve_metadata(book: Book, input_path: Path, voice: str,
                     cli: dict[str, str | None] | None = None) -> BookMetadata:
    """Priority: command-line flags > book.yaml > what was detected in the book."""
    values = {
        "title": book.title,
        "author": book.author,
        "narrator": narrator_for_voice(voice),
        "year": book.year,
        "description": book.description,
        "genre": book.genre,
    }
    for source in (load_book_yaml(input_path.parent / BOOK_YAML),
                   {k: v for k, v in (cli or {}).items() if v is not None}):
        for key, value in source.items():
            if key in FIELDS and str(value).strip():
                values[key] = str(value).strip()
    return BookMetadata(**values)


def credit_texts(meta: BookMetadata) -> tuple[str, str]:
    """The sentences spoken as the opening and the closing credits.

    A missing author or narrator leaves that part out. The default narrator "Kokoro – <voice>" is
    spoken as "Kokoro", so the voice's code name is not read out.
    """
    by = f", by {meta.author}" if meta.author else ""
    narrator = re.sub(r"\s*\u2013\s*\S+$", "", meta.narrator).strip()
    opening = f"{meta.title}{by}."
    if narrator:
        opening += f" Narrated by {narrator}."
    closing = f"This concludes {meta.title}{by}."
    return opening, closing
