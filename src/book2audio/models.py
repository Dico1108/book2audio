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
