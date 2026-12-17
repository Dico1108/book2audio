"""Listening position: the store, and the routes that save and return it."""

import pytest
from fastapi.testclient import TestClient

from book2audio.models import Book, Chapter
from book2audio.pipeline import RunOptions, write_book_manifest
from book2audio.progress import ProgressStore
from book2audio.quotes import QuoteStore
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def test_store_keeps_latest_position_per_book(tmp_path):
    store = ProgressStore(tmp_path / "progress.json")
    store.set("book-a", 2, 120.5, 900.0)
    store.set("book-b", 0, 10.0, 300.0)
    store.set("book-a", 3, 42.0, 800.0)  # moved on: replaces the old entry
    data = store.all()
    assert data["book-a"]["index"] == 3
    assert data["book-a"]["time"] == 42.0
    assert set(data) == {"book-a", "book-b"}
    assert ProgressStore(tmp_path / "progress.json").all() == data  # survives a restart


def test_store_rejects_bad_positions(tmp_path):
    store = ProgressStore(tmp_path / "progress.json")
    with pytest.raises(ValueError):
        store.set("x", -1, 0.0, 0.0)
    with pytest.raises(ValueError):
        store.set("x", 0, float("nan"), 0.0)
    with pytest.raises(ValueError):
        store.set("x", 0, 1.0, -5.0)


@pytest.fixture
def client(tmp_path, fake_engine) -> TestClient:
    output_root = tmp_path / "output"
    book = Book(title="Sample", author="Ada", chapters=[
        Chapter(title="One", text="first"), Chapter(title="Two", text="second"),
    ])
    out = output_root / "sample"
    (out / "chapters").mkdir(parents=True)
    write_book_manifest(out, book, "sample", "Sample.m4b", ["01 - One.mp3", "02 - Two.mp3"])
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=output_root)
    manager = JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=False)
    return TestClient(create_app(manager, output_root, None, QuoteStore(tmp_path / "q.json")))


def test_put_then_get_progress(client):
    assert client.get("/api/progress").json() == {}
    saved = client.put("/api/progress/sample", json={"index": 1, "time": 33.5, "duration": 600}).json()
    assert saved["index"] == 1 and saved["time"] == 33.5
    everything = client.get("/api/progress").json()
    assert everything["sample"]["index"] == 1


def test_progress_for_unknown_book_or_chapter_is_refused(client):
    assert client.put("/api/progress/nothing", json={"index": 0, "time": 1}).status_code == 404
    assert client.put("/api/progress/sample", json={"index": 5, "time": 1}).status_code == 400
    assert client.put("/api/progress/sample", json={"index": -1, "time": 1}).status_code == 422
