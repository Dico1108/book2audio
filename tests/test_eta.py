"""Time-left estimates, progress events while voicing, and the stalled flag on jobs."""

import time

import numpy as np

from book2audio.models import Book, Chapter
from book2audio.pipeline import DEFAULT_CHARS_PER_SECOND, VoiceClock, format_duration, synthesize_chapters
from book2audio.tts import SpokenWord
from book2audio.web.jobs import RUNNING, STALL_SECONDS, Job


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_eta_uses_default_speed_before_it_has_measured_anything():
    clock = FakeClock()
    voice = VoiceClock(800, clock=clock)
    assert voice.eta_seconds() == 800 / DEFAULT_CHARS_PER_SECOND


def test_eta_follows_the_measured_speed_of_this_run():
    clock = FakeClock()
    voice = VoiceClock(1000, clock=clock)
    clock.now = 20.0
    voice.add(400)  # 400 characters in 20 s = 20 characters a second
    assert voice.percent() == 40
    assert voice.eta_seconds() == 600 / 20


def test_percent_never_passes_100_and_eta_never_goes_negative():
    clock = FakeClock()
    voice = VoiceClock(100, clock=clock)
    clock.now = 30.0
    voice.add(150)
    assert voice.percent() == 100
    assert voice.eta_seconds() == 0


def test_format_duration_wording():
    assert format_duration(20) == "under a minute"
    assert format_duration(12 * 60) == "about 12 min"
    assert format_duration(2 * 3600 + 5 * 60) == "about 2 h 5 min"


class ProgressEngine:
    sample_rate = 24_000
    reports_progress = True

    def synthesize_timed(self, text, voice, on_progress=None):
        half = len(text) // 2
        if on_progress:
            on_progress(half)
            on_progress(len(text) - half)
        audio = np.zeros(int(self.sample_rate * 0.25), dtype=np.float32)
        return audio, [SpokenWord("word", 0.0, 0.25)]


def test_voicing_reports_progress_and_finishes_at_100(tmp_path):
    book = Book(title="B", author="A", chapters=[
        Chapter(title="One", text="a" * 300),
        Chapter(title="Two", text="b" * 300),
    ])
    events: list[dict] = []
    synthesize_chapters(book, ProgressEngine(), "af_heart", tmp_path / "wav", [], lambda m: None,
                        progress=events.append)
    voicing = [e for e in events if e["phase"] == "voicing"]
    assert voicing[0]["chapters"] == 2 and voicing[0]["percent"] == 0
    assert voicing[-1]["percent"] == 100
    assert voicing[-1]["chapter"] == 2
    assert all(e["eta_seconds"] >= 0 for e in voicing)


def test_job_is_flagged_as_stalled_only_while_running_and_silent():
    job = Job(id="x", filename="book.epub", status=RUNNING)
    job.updated = time.time() - STALL_SECONDS - 5
    assert job.to_dict()["stalled"] is True
    job.updated = time.time()
    assert job.to_dict()["stalled"] is False
    job.status = "done"
    job.updated = time.time() - STALL_SECONDS - 5
    assert job.to_dict()["stalled"] is False
