from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Chapter:
    title: str
    text: str


@dataclass
class Book:
    title: str
    author: str = ""
    chapters: list[Chapter] = field(default_factory=list)
    narrator: str = ""
    year: str = ""
    description: str = ""
    genre: str = ""
    cover_image: bytes | None = None  # the EPUB's own cover picture, as found in the file
