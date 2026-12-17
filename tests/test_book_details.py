"""Editing a book's title, author, voice label and cover colour, without touching book.json."""

from fastapi.testclient import TestClient

from book2audio.book_details import load, update
from book2audio.models import Book, Chapter
from book2audio.pipeline import RunOptions, write_book_manifest
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def _setup(tmp_path, voice="bm_george"):
    out = tmp_path / "output" / "sample"
    out.mkdir(parents=True)
    book = Book(title="Sample", author="Ada", chapters=[Chapter(title="One", text="Hello")])
    write_book_manifest(out, book, "sample", "Sample.m4b", ["01 - One.mp3"], voice=voice)
    manager = JobManager(lambda: None, tmp_path / "uploads", RunOptions(), start_worker=False)
    return TestClient(create_app(manager, tmp_path / "output", password=None)), out


def test_edits_show_in_the_summary_and_book_json_is_unchanged(tmp_path):
    client, out = _setup(tmp_path)
    before = (out / "book.json").read_text(encoding="utf-8")
    resp = client.put("/api/books/sample/details", json={
        "title": "A Better Title", "author": "Grace", "voice_label": "Narrator", "color": "#6B2D3C",
    })
    assert resp.status_code == 200
    summary = resp.json()
    assert summary["title"] == "A Better Title"
    assert summary["author"] == "Grace"
    assert summary["color"] == "#6b2d3c"  # saved in lower case
    assert summary["voice"]["label"] == "Narrator"
    assert summary["voice"]["name"] == "bm_george"  # the real voice is not renamed
    assert (out / "book.json").read_text(encoding="utf-8") == before


def test_fields_not_sent_keep_their_value_and_empty_resets(tmp_path):
    client, out = _setup(tmp_path)
    client.put("/api/books/sample/details", json={"title": "New", "author": "Grace"})
    client.put("/api/books/sample/details", json={"author": "Hopper"})
    assert client.get("/api/books/sample").json()["title"] == "New"
    summary = client.put("/api/books/sample/details", json={"title": "", "author": ""}).json()
    assert summary["title"] == "Sample"
    assert summary["author"] == "Ada"


def test_bad_values_are_refused_and_nothing_is_saved(tmp_path):
    client, out = _setup(tmp_path)
    assert client.put("/api/books/sample/details", json={"color": "red"}).status_code == 400
    assert client.put("/api/books/sample/details", json={"title": "x" * 201}).status_code == 400
    assert not (out / "details.json").exists()


def test_unknown_book_is_not_found(tmp_path):
    client, _ = _setup(tmp_path)
    assert client.put("/api/books/nope/details", json={"title": "x"}).status_code == 404


def test_update_helper_rejects_unknown_fields(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    try:
        update(folder, {"speed": "fast"})
    except ValueError:
        pass
    else:
        raise AssertionError("unknown field was accepted")
    assert load(folder) == {}
