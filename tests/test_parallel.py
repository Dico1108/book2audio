"""Chapters rendered in parallel worker processes give the same files as one engine rendering them in turn."""

import numpy as np

from book2audio.models import Book, Chapter
from book2audio.pipeline import synthesize_chapters
from book2audio.tts import SpokenWord


class TaggedEngine:
    """Gives each chapter its own timings, so the test can tell which chapter ended up where."""

    sample_rate = 24_000

    def synthesize_timed(self, text, voice):
        first = text.split()[0]
        audio = np.zeros(int(self.sample_rate * 0.25), dtype=np.float32)
        return audio, [SpokenWord(first, 0.0, 0.25)]

    def synthesize(self, text, voice):
        return self.synthesize_timed(text, voice)[0]


def make_tagged_engine():
    # Module-level so that worker processes (started with "spawn") can import it.
    return TaggedEngine()


def _book():
    return Book(title="B", author="A", chapters=[
        Chapter(title="One", text="Alpha text"),
        Chapter(title="Two", text="Bravo text"),
        Chapter(title="Three", text="Charlie text"),
    ])


def test_parallel_chapters_match_sequential_output(tmp_path):
    seq_logs: list[str] = []
    seq_chapters, seq_words = synthesize_chapters(_book(), TaggedEngine(), "af_heart",
                                                  tmp_path / "seq", [], seq_logs.append)

    par_logs: list[str] = []
    par_chapters, par_words = synthesize_chapters(_book(), None, "af_heart", tmp_path / "par", [],
                                                  par_logs.append, jobs=2,
                                                  engine_factory=make_tagged_engine)

    # The spoken text starts with the chapter title, so the first spoken word is the title's first word.
    assert [w[0].text for w in par_words] == [w[0].text for w in seq_words] == ["One.", "Two.", "Three."]
    assert [c.title for c in par_chapters] == ["One", "Two", "Three"]
    for chapter in par_chapters:
        assert chapter.wav.exists() and chapter.wav.stat().st_size > 0
    assert len(list((tmp_path / "par").glob("*.words.json"))) == 3
    # Each chapter is voiced as two parts: its spoken title, then its body.
    assert sum("done" in line for line in par_logs) == 6


def test_parallel_run_resumes_finished_chapters(tmp_path):
    book = _book()
    synthesize_chapters(book, None, "af_heart", tmp_path / "wav", [], lambda m: None,
                        jobs=2, engine_factory=make_tagged_engine)
    logs: list[str] = []
    synthesize_chapters(book, None, "af_heart", tmp_path / "wav", [], logs.append,
                        jobs=2, engine_factory=make_tagged_engine)
    assert all("already done, skipping" in line for line in logs)
    assert len(logs) == 3
