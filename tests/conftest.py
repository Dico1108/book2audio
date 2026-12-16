"""Sample inputs generated in code (no copyrighted material)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pymupdf
import pytest
from ebooklib import epub


SAMPLE_TEXT = (
    "This is a short sample book written for testing. "
    "It has a couple of sentences so the text layer is clearly present. "
    "Nothing here is copyrighted."
)


def make_sample_epub(path: Path) -> Path:
    book = epub.EpubBook()
    book.set_identifier("book2audio-test-1")
    book.set_title("The Sample Book")
    book.set_language("en")
    book.add_author("Ada Tester")

    ch1 = epub.EpubHtml(title="Chapter One", file_name="chap_01.xhtml", lang="en")
    ch1.content = (
        "<html><body><h1>Chapter One</h1>"
        "<p>It was a quiet morning in a small town.</p>"
        "<p>Nobody expected the bell to ring.</p></body></html>"
    )
    ch2 = epub.EpubHtml(title="Chapter Two", file_name="chap_02.xhtml", lang="en")
    ch2.content = (
        "<html><body><h1>Chapter Two</h1>"
        "<p>By evening the town was talking about it.</p></body></html>"
    )
    book.add_item(ch1)
    book.add_item(ch2)
    book.toc = (
        epub.Link("chap_01.xhtml", "Chapter One", "c1"),
        epub.Link("chap_02.xhtml", "Chapter Two", "c2"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", ch1, ch2]
    epub.write_epub(str(path), book)
    return path


def make_text_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 520, 760), SAMPLE_TEXT, fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


def make_scanned_pdf(path: Path) -> Path:
    """A page with no text layer (just a grey box), like a scan."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(72, 72, 400, 400), color=(0, 0, 0), fill=(0.6, 0.6, 0.6))
    doc.save(str(path))
    doc.close()
    return path


class FakeEngine:
    """Stands in for Kokoro: returns a short tone per call, so tests need no model download."""

    sample_rate = 24_000

    def __init__(self) -> None:
        self.calls: list[str] = []

    def synthesize(self, text: str, voice: str) -> np.ndarray:
        self.calls.append(text)
        t = np.arange(int(self.sample_rate * 0.25)) / self.sample_rate
        return (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


@pytest.fixture
def sample_epub(tmp_path: Path) -> Path:
    return make_sample_epub(tmp_path / "sample.epub")


@pytest.fixture
def text_pdf(tmp_path: Path) -> Path:
    return make_text_pdf(tmp_path / "sample_text.pdf")


@pytest.fixture
def scanned_pdf(tmp_path: Path) -> Path:
    return make_scanned_pdf(tmp_path / "sample_scan.pdf")


@pytest.fixture
def fake_engine() -> FakeEngine:
    return FakeEngine()
