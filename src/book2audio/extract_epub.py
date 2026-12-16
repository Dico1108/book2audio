from __future__ import annotations

from pathlib import Path

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from .models import Book, Chapter

BLOCK_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre"]


def _dc(book: epub.EpubBook, name: str) -> str:
    values = book.get_metadata("DC", name)
    return values[0][0].strip() if values and values[0][0] else ""


def _toc_entries(items, out: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Flatten the nested EPUB table of contents into (href, title) pairs."""
    for entry in items:
        if isinstance(entry, tuple):  # (Section, [children])
            section, children = entry
            href = getattr(section, "href", "") or ""
            if href:
                out.append((href, getattr(section, "title", "") or ""))
            _toc_entries(children, out)
        elif getattr(entry, "href", None):
            out.append((entry.href, entry.title or ""))
    return out


def _html_to_text(content: bytes) -> str:
    soup = BeautifulSoup(content, "html.parser")
    for junk in soup(["script", "style", "nav"]):
        junk.decompose()
    blocks = soup.find_all(BLOCK_TAGS)
    if blocks:
        parts = [el.get_text(" ", strip=True) for el in blocks]
    else:
        parts = [soup.get_text("\n", strip=True)]
    return "\n\n".join(p for p in parts if p)


def extract_epub(path: Path) -> Book:
    """Read an EPUB. The table of contents decides where chapters start."""
    book = epub.read_epub(str(path))
    title = _dc(book, "title") or path.stem
    author = _dc(book, "creator")

    # Map each TOC target file (without #fragment) to its chapter title. First entry wins.
    toc_titles: dict[str, str] = {}
    for href, toc_title in _toc_entries(book.toc, []):
        name = Path(href.split("#", 1)[0]).name
        toc_titles.setdefault(name, toc_title)

    chapters: list[Chapter] = []
    current: Chapter | None = None
    for idref, _linear in book.spine:
        item = book.get_item_with_id(idref)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        name = Path(item.file_name).name
        text = _html_to_text(item.get_content())
        if name in toc_titles:
            current = Chapter(title=toc_titles[name], text="")
            chapters.append(current)
        if current is None:
            # Content before the first TOC entry (cover, title page, etc.)
            current = Chapter(title="Front matter", text="")
            chapters.append(current)
        if text:
            current.text += text + "\n\n"

    chapters = [c for c in chapters if c.text.strip()]
    if not chapters:
        raise ValueError(f"No readable text found in {path.name}")
    if len(chapters) == 1 and chapters[0].title == "Front matter":
        chapters[0].title = title
    for c in chapters:
        c.text = c.text.strip()
    return Book(title=title, author=author, chapters=chapters)
