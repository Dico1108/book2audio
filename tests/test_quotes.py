"""Quotes: the store (sorting, tags, delete) and the routes that save book text and quotes.

No TTS or ffmpeg is needed: the book.json manifest is written by hand here.
"""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from book2audio.pipeline import RunOptions, write_book_manifest
from book2audio.models import Book, Chapter
from book2audio.quotes import MAX_QUOTE_CHARS, MAX_TAGS, QuoteStore
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def _write_book(output_root: Path, stem: str = "sample") -> None:
    book = Book(
        title="The Sample Book",
        author="Ada Tester",
        chapters=[
            Chapter(title="Chapter One", text="It was a dark night. The rain fell.\n\nMorning came."),
            Chapter(title="Chapter Two", text="A second chapter, with a quote-worthy line."),
        ],
    )
    out = output_root / stem
    (out / "chapters").mkdir(parents=True)
    write_book_manifest(out, book, stem, "The Sample Book.m4b", ["01 - Chapter One.mp3", "02 - Chapter Two.mp3"])
    (out / "The Sample Book.m4b").write_bytes(b"fake")


@pytest.fixture
def store(tmp_path) -> QuoteStore:
    return QuoteStore(tmp_path / "quotes.json")


def _add(store: QuoteStore, text: str, **kw) -> dict:
    defaults = dict(book_stem="sample", book_title="The Sample Book", author="Ada Tester",
                    chapter_number=1, chapter_title="Chapter One", position_seconds=None)
    defaults.update(kw)
    return store.add(text=text, **defaults)


@pytest.fixture
def client(tmp_path, fake_engine) -> TestClient:
    output_root = tmp_path / "output"
    _write_book(output_root)
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "work", output_root=output_root)
    manager = JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=False)
    quotes = QuoteStore(tmp_path / "quotes.json")
    return TestClient(create_app(manager, output_root, None, quotes))


# ---------- store ----------

def test_add_and_list_newest_first(store):
    first = _add(store, "first quote")
    time.sleep(1.1)  # timestamps have one-second resolution
    second = _add(store, "second quote")
    assert [q["id"] for q in store.list("date")] == [second["id"], first["id"]]


def test_sort_by_author_then_book(store):
    _add(store, "b", author="Zed Writer", book_title="Alpha")
    _add(store, "a", author="Amy Author", book_title="Zeta")
    _add(store, "c", author="Amy Author", book_title="Beta")
    order = [(q["author"], q["book_title"]) for q in store.list("book")]
    assert order == [("Amy Author", "Beta"), ("Amy Author", "Zeta"), ("Zed Writer", "Alpha")]


def test_sort_by_tag_puts_untagged_last(store):
    _add(store, "untagged")
    _add(store, "bravo", tags=["bravo"])
    _add(store, "alpha", tags=["Alpha", "zzz"])
    texts = [q["text"] for q in store.list("tag")]
    assert texts == ["alpha", "bravo", "untagged"]


def test_unknown_sort_is_rejected(store):
    with pytest.raises(ValueError):
        store.list("color")


def test_tags_are_trimmed_and_deduplicated_case_insensitively(store):
    quote = _add(store, "text", tags=["  History ", "history", "", "Quotes"])
    assert quote["tags"] == ["History", "Quotes"]


def test_too_many_tags_rejected(store):
    with pytest.raises(ValueError):
        _add(store, "text", tags=[f"tag{i}" for i in range(MAX_TAGS + 1)])


def test_empty_and_oversize_quotes_rejected(store):
    with pytest.raises(ValueError):
        _add(store, "   ")
    with pytest.raises(ValueError):
        _add(store, "x" * (MAX_QUOTE_CHARS + 1))


def test_set_tags_and_delete(store):
    quote = _add(store, "text", tags=["old"])
    updated = store.set_tags(quote["id"], ["new"])
    assert updated["tags"] == ["new"]
    store.delete(quote["id"])
    assert store.list() == []
    with pytest.raises(KeyError):
        store.delete(quote["id"])


def test_store_survives_reopen(tmp_path):
    path = tmp_path / "quotes.json"
    _add(QuoteStore(path), "kept")
    assert [q["text"] for q in QuoteStore(path).list()] == ["kept"]


# ---------- routes ----------

def test_book_summary_and_chapter_text(client):
    book = client.get("/api/books/sample").json()
    assert book["title"] == "The Sample Book"
    assert book["author"] == "Ada Tester"
    assert [c["number"] for c in book["chapters"]] == [1, 2]
    assert book["m4b"] == "sample/The Sample Book.m4b"

    chapter = client.get("/api/books/sample/chapters/1").json()
    assert "dark night" in chapter["text"]
    assert chapter["mp3"] == "sample/chapters/01 - Chapter One.mp3"


def test_missing_book_or_chapter(client):
    assert client.get("/api/books/nothing").status_code == 404
    assert client.get("/api/books/sample/chapters/9").status_code == 404


def test_book_stem_cannot_escape_output_folder(client):
    assert client.get("/api/books/..%2F..%2Fsecret").status_code == 404


def test_save_quote_then_list_sorted_by_book(client):
    saved = client.post("/api/quotes", json={
        "book_stem": "sample",
        "chapter_number": 2,
        "text": "quote-worthy line",
        "position_seconds": 12.5,
        "tags": ["favourite"],
    })
    assert saved.status_code == 200
    body = saved.json()
    assert body["book_title"] == "The Sample Book"
    assert body["chapter_title"] == "Chapter Two"
    assert body["position_seconds"] == 12.5

    listed = client.get("/api/quotes?sort=book").json()
    assert [q["id"] for q in listed] == [body["id"]]


def test_quote_for_unknown_chapter_rejected(client):
    response = client.post("/api/quotes", json={"book_stem": "sample", "chapter_number": 7, "text": "x"})
    assert response.status_code == 404


def test_quote_too_long_rejected(client):
    response = client.post("/api/quotes", json={
        "book_stem": "sample", "chapter_number": 1, "text": "x" * (MAX_QUOTE_CHARS + 1),
    })
    assert response.status_code == 400


def test_update_tags_and_delete_quote(client):
    quote = client.post("/api/quotes", json={"book_stem": "sample", "chapter_number": 1, "text": "tag me"}).json()
    tagged = client.put(f"/api/quotes/{quote['id']}/tags", json={"tags": ["war", "ideas"]}).json()
    assert tagged["tags"] == ["war", "ideas"]

    assert client.delete(f"/api/quotes/{quote['id']}").status_code == 200
    assert client.get("/api/quotes").json() == []
    assert client.delete(f"/api/quotes/{quote['id']}").status_code == 404


def test_bad_sort_value_is_400(client):
    assert client.get("/api/quotes?sort=nonsense").status_code == 400


def test_book_without_saved_text_says_so(tmp_path, fake_engine):
    output_root = tmp_path / "output"
    (output_root / "old" / "chapters").mkdir(parents=True)
    (output_root / "old" / "old.m4b").write_bytes(b"fake")
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "work", output_root=output_root)
    manager = JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=False)
    client = TestClient(create_app(manager, output_root, None, QuoteStore(tmp_path / "q.json")))
    response = client.get("/api/books/old")
    assert response.status_code == 404
    assert "made again" in response.json()["detail"]
