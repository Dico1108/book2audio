"""Web app tests. No real TTS and no Claude calls: the fake engine stands in for Kokoro."""

import base64
import shutil
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from book2audio.pipeline import RunOptions
from book2audio.web.app import create_app
from book2audio.web.jobs import AWAITING_APPROVAL, CANCELLED, DONE, JobManager

HAS_FFMPEG = shutil.which("ffmpeg") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")


def _manager(tmp_path: Path, fake_engine, start_worker: bool = True) -> JobManager:
    opts = RunOptions(
        pronunciations=tmp_path / "none.txt",
        work_root=tmp_path / "work",
        output_root=tmp_path / "output",
    )
    return JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=start_worker)


def _wait_for(client: TestClient, job_id: str, statuses: set[str], timeout: float = 90.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.2)
    raise AssertionError(f"job did not reach {statuses}: last status {job['status']}")


@needs_ffmpeg
def test_upload_epub_then_listen_and_download(tmp_path, sample_epub, fake_engine):
    manager = _manager(tmp_path, fake_engine)
    client = TestClient(create_app(manager, tmp_path / "output", password=None))

    with open(sample_epub, "rb") as f:
        resp = client.post("/api/jobs", files={"file": ("sample.epub", f, "application/epub+zip")})
    assert resp.status_code == 200
    job_id = resp.json()["id"]

    job = _wait_for(client, job_id, {DONE})
    assert job["m4b"].endswith(".m4b")
    assert len(job["chapters"]) == 4  # the two chapters plus the opening and end credits

    audio = client.get(f"/files/{job['m4b']}")
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/mp4")

    download = client.get(f"/files/{job['m4b']}?download=1")
    assert "attachment" in download.headers.get("content-disposition", "")

    library = client.get("/api/library").json()
    assert any(item["m4b"] == job["m4b"] for item in library)


def test_unsupported_file_is_rejected(tmp_path, fake_engine):
    client = TestClient(create_app(_manager(tmp_path, fake_engine, start_worker=False), tmp_path / "output", None))
    resp = client.post("/api/jobs", files={"file": ("notes.docx", b"hello", "application/octet-stream")})
    assert resp.status_code == 400
    assert "pdf, .epub and .txt" in resp.json()["detail"].lower()


def test_password_guard(tmp_path, fake_engine):
    client = TestClient(create_app(_manager(tmp_path, fake_engine, start_worker=False), tmp_path / "output", "s3cret"))
    assert client.get("/api/jobs").status_code == 401
    wrong = base64.b64encode(b"user:nope").decode()
    assert client.get("/api/jobs", headers={"Authorization": f"Basic {wrong}"}).status_code == 401
    right = base64.b64encode(b"anyone:s3cret").decode()
    assert client.get("/api/jobs", headers={"Authorization": f"Basic {right}"}).status_code == 200


def test_files_cannot_escape_output_folder(tmp_path, fake_engine):
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")
    output = tmp_path / "output"
    output.mkdir()
    client = TestClient(create_app(_manager(tmp_path, fake_engine, start_worker=False), output, None))
    assert client.get("/files/%2E%2E/secret.txt").status_code == 404
    assert client.get("/files/..%5Csecret.txt").status_code == 404


def test_approve_is_refused_when_not_waiting(tmp_path, fake_engine):
    client = TestClient(create_app(_manager(tmp_path, fake_engine, start_worker=False), tmp_path / "output", None))
    resp = client.post("/api/jobs?no_claude=true", files={"file": ("essay.txt", b"Some text here.", "text/plain")})
    job_id = resp.json()["id"]
    assert client.post(f"/api/jobs/{job_id}/approve?yes=true").status_code == 409
    assert client.post("/api/jobs/doesnotexist/approve").status_code == 404


@needs_ffmpeg
def test_claude_job_waits_for_approval_and_can_be_cancelled(tmp_path, fake_engine):
    manager = _manager(tmp_path, fake_engine, start_worker=False)
    client = TestClient(create_app(manager, tmp_path / "output", None))
    resp = client.post("/api/jobs?no_claude=false",
                       files={"file": ("essay.txt", b"A short essay. It has two sentences.", "text/plain")})
    job_id = resp.json()["id"]

    worker = threading.Thread(target=manager._run, args=(job_id,), daemon=True)
    worker.start()
    job = _wait_for(client, job_id, {AWAITING_APPROVAL})
    assert "Send these chunks to Claude" in job["question"]

    client.post(f"/api/jobs/{job_id}/approve?yes=false")
    worker.join(timeout=30)
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == CANCELLED
