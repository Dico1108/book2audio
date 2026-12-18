from __future__ import annotations

import re
from pathlib import Path

import pymupdf


def pdf_metadata(path: Path) -> tuple[str, str]:
    """Return (title, author). Title falls back to the filename, as the spec asks."""
    with pymupdf.open(path) as doc:
        meta = doc.metadata or {}
    title = (meta.get("title") or "").strip() or path.stem.replace("_", " ").replace("-", " ").strip()
    author = (meta.get("author") or "").strip()
    return title, author


def pdf_extra_metadata(path: Path) -> dict[str, str]:
    """Year (from the creation date) and description (the PDF subject), where the PDF has them."""
    with pymupdf.open(path) as doc:
        meta = doc.metadata or {}
    year_match = re.search(r"(\d{4})", meta.get("creationDate") or "")
    return {
        "year": year_match.group(1) if year_match else "",
        "description": (meta.get("subject") or "").strip(),
    }


def pdf_page_texts(path: Path) -> list[str]:
    """Text of every page, in page order. Column order is left to the cleanup step."""
    with pymupdf.open(path) as doc:
        return [page.get_text("text") for page in doc]


def pdf_page_count(path: Path) -> int:
    with pymupdf.open(path) as doc:
        return doc.page_count


def render_pages_png(path: Path, page_indexes: list[int], dpi: int = 150) -> list[bytes]:
    """Render the given (0-based) pages to PNG bytes."""
    zoom = dpi / 72
    matrix = pymupdf.Matrix(zoom, zoom)
    images: list[bytes] = []
    with pymupdf.open(path) as doc:
        for index in page_indexes:
            pix = doc[index].get_pixmap(matrix=matrix)
            images.append(pix.tobytes("png"))
    return images
