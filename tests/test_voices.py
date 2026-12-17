"""Voice choice: the list of voices, sample clips, and the voice each job uses."""

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from book2audio.pipeline import RunOptions
from book2audio.quotes import QuoteStore
from book2audio.voices import VOICE_BY_NAME, VOICES, is_known_voice, sample_path
from book2audio.web import jobs as jobs_module
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


class VoiceRecorder:
    sample_rate = 24_000

    def __init__(self) -> None:
        self.voices: list[str] = []

    def synthesize(self, text: str, voice: str) -> np.ndarray:
        self.voices.append(voice)
        return np.zeros(int(self.sample_rate * 0.1), dtype=np.float32)


def test_voices_are_english_only_and_unique():
    names = [v.name for v in VOICES]
    assert len(names) == len(set(names))
    assert names, "voice list is empty"
    assert all(n[0] in ("a", "b") for n in names), "only American and British English voices"
    assert is_known_voice("af_heart")
    assert not is_known_voice("ef_dora")  # Spanish is not offered
    assert VOICE_BY_NAME["bm_george"].accent == "British"
    assert VOICE_BY_NAME["am_michael"].gender == "Male"


def test_unknown_voice_rejected_on_upload(tmp_path):
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=tmp_path / "o")
    manager = JobManager(lambda: VoiceRecorder(), tmp_path / "uploads", opts, start_worker=False)
    with pytest.raises(ValueError):
        manager.submit("book.txt", b"hello", voice="xx_nobody")


def test_api_voices_lists_samples_once_made(tmp_path):
    output_root = tmp_path / "output"
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=output_root)
    manager = JobManager(lambda: VoiceRecorder(), tmp_path / "uploads", opts, start_worker=False)
    client = TestClient(create_app(manager, output_root, None, QuoteStore(tmp_path / "q.json")))

    before = {v["name"]: v for v in client.get("/api/voices").json()}
    assert before["af_heart"]["sample"] is None

    sample = sample_path(output_root, "af_heart")
    sample.parent.mkdir(parents=True)
    sample.write_bytes(b"not really mp3")
    after = {v["name"]: v for v in client.get("/api/voices").json()}
    assert after["af_heart"]["sample"] == "voice_samples/af_heart.mp3"
    assert client.get("/files/" + after["af_heart"]["sample"]).status_code == 200


def test_job_runs_with_the_voice_it_was_sent_with(tmp_path, monkeypatch):
    seen = {}

    def fake_build(path, engine, opts, ask, log, engine_factory=None, progress=None):
        seen["voice"] = opts.voice
        m4b = opts.output_root / "Book" / "Book.m4b"
        m4b.parent.mkdir(parents=True, exist_ok=True)
        m4b.write_bytes(b"fake")
        return m4b

    monkeypatch.setattr(jobs_module, "build_audiobook", fake_build)
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w",
                      output_root=tmp_path / "o", voice="af_heart")
    manager = JobManager(lambda: VoiceRecorder(), tmp_path / "uploads", opts, start_worker=False)

    job = manager.submit("Book.txt", b"hello world", no_claude=True, voice="bm_george")
    manager._run(job.id)
    assert seen["voice"] == "bm_george"

    job2 = manager.submit("Book.txt", b"hello again", no_claude=True)
    manager._run(job2.id)
    assert seen["voice"] == "af_heart"  # no choice made: the server default
