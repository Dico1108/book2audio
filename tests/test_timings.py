"""Read-along: matching spoken words to page words, saving timings, and the routes that serve them."""

import numpy as np
from fastapi.testclient import TestClient

from book2audio.models import Book, Chapter
from book2audio.pipeline import RunOptions, synthesize_chapters, write_book_manifest
from book2audio.progress import ProgressStore
from book2audio.quotes import QuoteStore
from book2audio.timings import align_words
from book2audio.tts import SpokenWord
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def test_align_skips_the_spoken_title_and_matches_page_words():
    spoken = [
        SpokenWord("Chapter", 0.0, 0.4), SpokenWord("One", 0.4, 0.8),   # the title, spoken first
        SpokenWord("Hello", 1.0, 1.3), SpokenWord("world", 1.3, 1.8),
    ]
    assert align_words(["Hello", "world."], spoken) == [(1.0, 1.3), (1.3, 1.8)]


def test_align_joins_words_the_voice_split_into_tokens():
    spoken = [SpokenWord("don", 0.0, 0.2), SpokenWord("'", 0.2, 0.25), SpokenWord("t", 0.25, 0.4)]
    assert align_words(["don't"], spoken) == [(0.0, 0.4)]


def test_unmatched_page_word_takes_the_previous_time():
    spoken = [SpokenWord("one", 0.0, 0.5), SpokenWord("three", 1.0, 1.5)]
    timings = align_words(["one", "two", "three"], spoken)
    assert timings[0] == (0.0, 0.5)
    assert timings[1] == (0.5, 0.5)  # "two" was not spoken as a separate word
    assert timings[2] == (1.0, 1.5)


def test_punctuation_only_word_takes_no_time():
    spoken = [SpokenWord("Hi", 0.0, 0.3)]
    assert align_words(["Hi", "—"], spoken) == [(0.0, 0.3), (0.3, 0.3)]


class TimedEngine:
    sample_rate = 24_000

    def synthesize_timed(self, text, voice):
        audio = np.zeros(int(self.sample_rate * 0.5), dtype=np.float32)
        return audio, [SpokenWord("Hello", 0.0, 0.2), SpokenWord("there", 0.2, 0.5)]

    def synthesize(self, text, voice):
        return self.synthesize_timed(text, voice)[0]


def test_synthesis_saves_word_timings_and_reuses_them(tmp_path):
    book = Book(title="B", author="A", chapters=[Chapter(title="One", text="Hello there")])
    logs: list[str] = []
    chapters, words = synthesize_chapters(book, TimedEngine(), "af_heart", tmp_path / "wav", [], logs.append,
                                          speak_titles=False)
    assert [w.text for w in words[0]] == ["Hello", "there"]
    timing_files = list((tmp_path / "wav").glob("*.words.json"))
    assert len(timing_files) == 1

    # A second run reuses the saved audio and timings instead of synthesizing again.
    _, again = synthesize_chapters(book, TimedEngine(), "af_heart", tmp_path / "wav", [], logs.append,
                                   speak_titles=False)
    assert [w.text for w in again[0]] == ["Hello", "there"]
    assert any("already done" in line for line in logs)


def _book_with_timings(output_root):
    book = Book(title="Sample", author="Ada", chapters=[Chapter(title="One", text="Hello there friend")])
    out = output_root / "sample"
    (out / "chapters").mkdir(parents=True)
    timings = [[(0.0, 0.2), (0.2, 0.5), (0.5, 0.9)]]
    write_book_manifest(out, book, "sample", "Sample.m4b", ["01 - One.mp3"], timings)
    (out / "Sample.m4b").write_bytes(b"fake")


def test_chapter_route_returns_words_and_timings(tmp_path, fake_engine):
    output_root = tmp_path / "output"
    _book_with_timings(output_root)
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=output_root)
    manager = JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=False)
    client = TestClient(create_app(manager, output_root, None, QuoteStore(tmp_path / "q.json")))

    chapter = client.get("/api/books/sample/chapters/1").json()
    assert chapter["words"] == ["Hello", "there", "friend"]
    assert chapter["timings"] == [[0.0, 0.2], [0.2, 0.5], [0.5, 0.9]]


def test_quote_keeps_its_word_range(tmp_path, fake_engine):
    output_root = tmp_path / "output"
    _book_with_timings(output_root)
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=output_root)
    manager = JobManager(lambda: fake_engine, tmp_path / "uploads", opts, start_worker=False)
    client = TestClient(create_app(manager, output_root, None, QuoteStore(tmp_path / "q.json")))

    saved = client.post("/api/quotes", json={
        "book_stem": "sample", "chapter_number": 1, "text": "there friend",
        "word_start": 1, "word_end": 2,
    }).json()
    assert saved["word_start"] == 1 and saved["word_end"] == 2

    # Quotes saved before read-along have no word range.
    older = client.post("/api/quotes", json={"book_stem": "sample", "chapter_number": 1, "text": "Hello"}).json()
    assert older["word_start"] is None
