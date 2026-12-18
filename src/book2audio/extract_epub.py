from __future__ import annotations

import posixpath
import re
import zipfile
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from .models import Book, Chapter

BLOCK_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre"]

# Front and back matter that is never read as a chapter of its own.
SKIPPED_TITLE = re.compile(
    r"^(cover|title page|half[- ]?title|copyright|contents|table of contents|also by|"
    r"dedication|about the (author|publisher)|imprint|colophon|blank)\b",
    re.IGNORECASE,
)
COPYRIGHT_TEXT = re.compile(r"copyright|all rights reserved|isbn", re.IGNORECASE)
COPYRIGHT_MAX_WORDS = 300  # a short page that mentions copyright is matter; a long chapter is not

_OPF_NS = "{http://www.idpf.org/2007/opf}"
_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"


def _dc(book: epub.EpubBook, name: str) -> str:
    values = book.get_metadata("DC", name)
    return values[0][0].strip() if values and values[0][0] else ""


def _plain(html_or_text: str) -> str:
    """Strip any HTML tags and tidy the whitespace."""
    return BeautifulSoup(html_or_text, "html.parser").get_text(" ", strip=True)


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


def _read_cover(path: Path) -> bytes | None:
    """The cover picture the EPUB declares: manifest 'cover-image', or <meta name="cover">."""
    try:
        with zipfile.ZipFile(path) as zf:
            container = ElementTree.fromstring(zf.read("META-INF/container.xml"))
            rootfile = container.find(f".//{_CONTAINER_NS}rootfile")
            if rootfile is None:
                return None
            opf_path = rootfile.get("full-path", "")
            root = ElementTree.fromstring(zf.read(opf_path))
            manifest = list(root.iter(f"{_OPF_NS}item"))
            href = next((i.get("href") for i in manifest
                         if "cover-image" in (i.get("properties") or "").split()), None)
            if href is None:
                cover_id = next((m.get("content") for m in root.iter(f"{_OPF_NS}meta")
                                 if m.get("name") == "cover"), None)
                href = next((i.get("href") for i in manifest if i.get("id") == cover_id), None)
            if not href:
                return None
            full = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), unquote(href)))
            return zf.read(full)
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return None


def _is_matter_to_skip(title: str, text: str) -> bool:
    if SKIPPED_TITLE.match(title.strip()):
        return True
    return bool(COPYRIGHT_TEXT.search(text)) and len(text.split()) <= COPYRIGHT_MAX_WORDS


def extract_epub(path: Path) -> Book:
    """Read an EPUB. The table of contents decides where chapters start and what they are called."""
    book = epub.read_epub(str(path))
    title = _dc(book, "title") or path.stem
    author = _dc(book, "creator")
    date = _dc(book, "date")
    year_match = re.search(r"\d{4}", date)
    subjects = [v[0].strip() for v in book.get_metadata("DC", "subject") if v and v[0] and v[0].strip()]
    description = _plain(_dc(book, "description"))

    # Map each TOC target file (without #fragment) to its TOC titles, in order. A file can have
    # two entries, e.g. "Part Two" and "The Storm" on the same page: they are joined as one name.
    toc_titles: dict[str, list[str]] = {}
    for href, toc_title in _toc_entries(book.toc, []):
        name = Path(href.split("#", 1)[0]).name
        names = toc_titles.setdefault(name, [])
        cleaned = _plain(toc_title)
        if cleaned and cleaned not in names:
            names.append(cleaned)

    chapters: list[Chapter] = []
    current: Chapter | None = None
    for idref, _linear in book.spine:
        item = book.get_item_with_id(idref)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        name = Path(item.file_name).name
        text = _html_to_text(item.get_content())
        if name in toc_titles:
            current = Chapter(title=": ".join(toc_titles[name]), text="")
            chapters.append(current)
        if current is None:
            # Content before the first TOC entry (cover, title page, etc.)
            current = Chapter(title="Front matter", text="")
            chapters.append(current)
        if text:
            current.text += text + "\n\n"

    chapters = [c for c in chapters if c.text.strip() and not _is_matter_to_skip(c.title, c.text)]
    if not chapters:
        raise ValueError(f"No readable text found in {path.name}")
    if len(chapters) == 1 and chapters[0].title == "Front matter":
        chapters[0].title = title
    for c in chapters:
        c.text = c.text.strip()
    return Book(
        title=title,
        author=author,
        chapters=chapters,
        year=year_match.group(0) if year_match else "",
        description=description,
        genre=subjects[0] if subjects else "",
        cover_image=_read_cover(path),
    )
