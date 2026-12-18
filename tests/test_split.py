"""Long chapters are voiced in parts and joined back into one chapter, with word times kept in order."""

import numpy as np

from book2audio import pipeline
from book2audio.models import Book, Chapter
from book2audio.pipeline import split_for_voicing, synthesize_chapters
from book2audio.tts import SpokenWord


def test_short_text_is_one_unchanged_part():
    assert split_for_voicing("Short text. Stays whole.", limit=100) == ["Short text. Stays whole."]


def test_long_text_is_cut_into_parts_that_keep_every_word():
    paragraph_one = " ".join(f"Sentence number {i} is here." for i in range(40))
    paragraph_two = "A second paragraph with a single sentence that runs on " + "and on " * 30 + "to the end."
    text = paragraph_one + "\n\n" + paragraph_two
    parts = split_for_voicing(text, limit=200)
    assert len(parts) > 1
    assert all(len(part) <= 200 for part in parts)
    assert " ".join(parts).split() == text.split()  # nothing lost or repeated


class FixedEngine:
    """Every call voices a quarter second of audio, with one word at the start."""

    sample_rate = 24_000

    def __init__(self):
        self.calls = 0

    def synthesize_timed(self, text, voice):
        self.calls += 1
        audio = np.zeros(int(self.sample_rate * 0.25), dtype=np.float32)
        return audio, [SpokenWord("word", 0.0, 0.1)]

    def synthesize(self, text, voice):
        return self.synthesize_timed(text, voice)[0]


def test_long_chapter_is_joined_with_shifted_word_times(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "MAX_PART_CHARS", 60)
    text = " ".join(f"Word{i} ends a sentence." for i in range(30))
    book = Book(title="B", author="A", chapters=[Chapter(title="One", text=text)])
    engine = FixedEngine()
    chapters, words = synthesize_chapters(book, engine, "af_heart", tmp_path / "wav", [], lambda m: None,
                                          speak_titles=False)

    parts = list((tmp_path / "wav" / "parts").glob("*.wav"))
    assert len(parts) == engine.calls and engine.calls > 2
    assert chapters[0].wav.exists()
    starts = [w.start for w in words[0]]
    assert starts == sorted(starts)
    assert starts[1] == 0.25  # the second part starts after the first part's quarter second
    assert len(words[0]) == engine.calls  # one word per part, in order


def test_saved_parts_are_reused_when_the_chapter_file_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "MAX_PART_CHARS", 60)
    text = " ".join(f"Word{i} ends a sentence." for i in range(30))
    book = Book(title="B", author="A", chapters=[Chapter(title="One", text=text)])
    first = FixedEngine()
    chapters, words = synthesize_chapters(book, first, "af_heart", tmp_path / "wav", [], lambda m: None)

    chapters[0].wav.unlink()  # the joined file is lost, the parts remain
    chapters[0].wav.with_suffix(".words.json").unlink()
    second = FixedEngine()
    synthesize_chapters(book, second, "af_heart", tmp_path / "wav", [], lambda m: None)
    assert second.calls == 0
    assert chapters[0].wav.exists()
