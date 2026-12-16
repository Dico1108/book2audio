from __future__ import annotations

from enum import Enum
from pathlib import Path

import pymupdf

# A PDF page with fewer extractable characters than this (on average) is treated as scanned.
SCANNED_MIN_CHARS_PER_PAGE = 50


class InputKind(str, Enum):
    EPUB = "epub"
    PDF_TEXT = "pdf_text"        # PDF with a text layer -> extract, then Claude cleanup
    PDF_SCANNED = "pdf_scanned"  # image-only PDF -> render pages, Claude transcribes
    TXT = "txt"                  # plain text -> Claude cleanup


def detect(path: Path) -> InputKind:
    """Work out what kind of input this is. PDFs are checked for a text layer."""
    suffix = path.suffix.lower()
    if suffix == ".epub":
        return InputKind.EPUB
    if suffix == ".txt":
        return InputKind.TXT
    if suffix == ".pdf":
        with pymupdf.open(path) as doc:
            pages = max(doc.page_count, 1)
            chars = sum(len(page.get_text("text").strip()) for page in doc)
        if chars / pages >= SCANNED_MIN_CHARS_PER_PAGE:
            return InputKind.PDF_TEXT
        return InputKind.PDF_SCANNED
    raise ValueError(f"Unsupported file type: {suffix or '(none)'}. Use .epub, .pdf or .txt")
