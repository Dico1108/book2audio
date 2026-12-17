"""Deleting a book from the library: only book folders inside the output folder are removed."""

from fastapi.testclient import TestClient

from book2audio.models import Book, Chapter
from book2audio.pipeline import RunOptions, write_book_manifest
from book2audio.progress import ProgressStore
from book2audio.quotes import QuoteStore
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def _setup(tmp_path, fake_engine):
    output_root = tmp_path / "output"
    out = output_root / "sample"
    (out / "chapters").mkdir(parents=True)
    book = Book(title="Sample", author="Ada", chapters=[Chapter(title="One", text="Hello")])
    write_book_manifest(out, book, "sample", "Sample.m4b", ["01 - One.mp3"])
    (out / "Sample.m4b").write_bytes(b"fake")
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=output_root)
    manager = JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=False)
    progress = ProgressStore(tmp_path / "progress.json")
    # create_app keeps its progress file next to the output folder, the same file as `progress` above.
    client = TestClient(create_app(manager, output_root, None, QuoteStore(tmp_path / "q.json")))
    return client, output_root, progress


def test_delete_removes_the_book_and_its_progress(tmp_path, fake_engine):
    client, output_root, progress = _setup(tmp_path, fake_engine)
    progress.set("sample", 0, 12.0, 100.0)

    response = client.delete("/api/books/sample")

    assert response.status_code == 200
    assert not (output_root / "sample").exists()
    assert "sample" not in progress.all()
    assert client.get("/api/library").json() == []


def test_delete_unknown_book_is_404(tmp_path, fake_engine):
    client, output_root, _ = _setup(tmp_path, fake_engine)
    assert client.delete("/api/books/nope").status_code == 404
    assert (output_root / "sample").exists()


def test_delete_cannot_reach_outside_the_output_folder(tmp_path, fake_engine):
    client, output_root, _ = _setup(tmp_path, fake_engine)
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "book.json").write_text("{}", encoding="utf-8")

    assert client.delete("/api/books/..").status_code == 404
    assert client.delete("/api/books/..%2Fkeep").status_code == 404
    assert keep.exists()
    assert (output_root / "sample").exists()
