"""The book summary says which voice read the book; older books without a record say so as None."""

from fastapi.testclient import TestClient

from book2audio.models import Book, Chapter
from book2audio.pipeline import RunOptions, write_book_manifest
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def _client(tmp_path):
    manager = JobManager(lambda: None, tmp_path / "uploads", RunOptions(), start_worker=False)
    return TestClient(create_app(manager, tmp_path / "output", password=None))


def test_summary_names_the_voice_that_read_the_book(tmp_path):
    out = tmp_path / "output" / "sample"
    out.mkdir(parents=True)
    book = Book(title="Sample", author="A", chapters=[Chapter(title="One", text="Hello")])
    write_book_manifest(out, book, "sample", "Sample.m4b", ["01 - One.mp3"], voice="bm_george")

    summary = _client(tmp_path).get("/api/books/sample").json()
    assert summary["voice"] == {"name": "bm_george", "label": "George", "accent": "British", "gender": "Male"}


def test_summary_for_an_older_book_has_no_voice(tmp_path):
    out = tmp_path / "output" / "old"
    out.mkdir(parents=True)
    book = Book(title="Old", author="", chapters=[Chapter(title="One", text="Hello")])
    write_book_manifest(out, book, "old", "Old.m4b", ["01 - One.mp3"])

    assert _client(tmp_path).get("/api/books/old").json()["voice"] is None
