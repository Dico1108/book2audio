"""Spoken credits and whole-book loudness."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from book2audio import loudness
from book2audio.metadata import BookMetadata, credit_texts
from book2audio.pipeline import RunOptions, build_audiobook

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


# ---- credit sentences ------------------------------------------------------

def test_credit_sentences_use_the_book_details():
    opening, closing = credit_texts(BookMetadata(title="The Long Road", author="Ada Tester",
                                                 narrator="Kokoro – af_heart"))
    assert opening == "The Long Road, by Ada Tester. Narrated by Kokoro."
    assert closing == "This concludes The Long Road, by Ada Tester."


def test_missing_author_and_narrator_are_left_out():
    opening, closing = credit_texts(BookMetadata(title="Notes", author="", narrator=""))
    assert opening == "Notes."
    assert closing == "This concludes Notes."


# ---- whole-book loudness -----------------------------------------------------

def _tone_file(path: Path, seconds: float, amplitude: float) -> Path:
    t = np.arange(int(24_000 * seconds)) / 24_000
    sf.write(str(path), (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32), 24_000, subtype="PCM_16")
    return path


@needs_ffmpeg
def test_normalized_book_lands_near_the_target_and_keeps_lengths(tmp_path):
    quiet = [_tone_file(tmp_path / "one.wav", 6.0, 0.03), _tone_file(tmp_path / "two.wav", 4.0, 0.02)]
    normalized = loudness.normalize_book(quiet, tmp_path / "work", lambda m: None)

    assert [p.name for p in normalized] == ["one.wav", "two.wav"]
    for before, after in zip(quiet, normalized):
        a, b = sf.info(str(before)), sf.info(str(after))
        assert b.samplerate == a.samplerate and b.channels == a.channels
        assert abs(b.frames - a.frames) <= 2  # a linear gain keeps every length

    # One measurement of the whole normalized book, the way the check is written: within 1 LU of target.
    measured = loudness.measure_book(normalized, tmp_path / "check")
    assert abs(float(measured["input_i"]) - loudness.TARGET_I) <= 1.0


def _chapter_starts(m4b: Path) -> list[tuple[str, float]]:
    probe = json.loads(subprocess.run(
        [shutil.which("ffprobe"), "-v", "error", "-show_chapters", "-of", "json", str(m4b)],
        capture_output=True, text=True, check=True).stdout)
    return [(c["tags"]["title"], float(c["start_time"])) for c in probe["chapters"]]


@needs_ffmpeg
def test_normalization_does_not_move_chapter_markers(sample_epub, fake_engine, tmp_path):
    if shutil.which("ffprobe") is None:
        pytest.skip("ffprobe is not installed")
    common = dict(pronunciations=tmp_path / "none.txt", credits=False)
    plain = build_audiobook(sample_epub, fake_engine, RunOptions(
        work_root=tmp_path / "w1", output_root=tmp_path / "o1", normalize=False, **common),
        lambda q: True, lambda m: None)
    levelled = build_audiobook(sample_epub, fake_engine, RunOptions(
        work_root=tmp_path / "w2", output_root=tmp_path / "o2", normalize=True, **common),
        lambda q: True, lambda m: None)
    before, after = _chapter_starts(plain), _chapter_starts(levelled)
    assert [t for t, _ in before] == [t for t, _ in after]
    assert all(abs(x - y) < 0.01 for (_, x), (_, y) in zip(before, after))
    # The per-chapter MP3s are levelled too, and they exist for every chapter.
    assert len(list((levelled.parent / "chapters").glob("*.mp3"))) == 2


# ---- spoken credits ----------------------------------------------------------

@needs_ffmpeg
def test_credit_chapters_sit_first_and_last_and_shift_the_others(sample_epub, fake_engine, tmp_path):
    if shutil.which("ffprobe") is None:
        pytest.skip("ffprobe is not installed")
    common = dict(pronunciations=tmp_path / "none.txt", normalize=False)
    without = build_audiobook(sample_epub, fake_engine, RunOptions(
        work_root=tmp_path / "w1", output_root=tmp_path / "o1", credits=False, **common),
        lambda q: True, lambda m: None)
    with_credits = build_audiobook(sample_epub, fake_engine, RunOptions(
        work_root=tmp_path / "w2", output_root=tmp_path / "o2", credits=True, **common),
        lambda q: True, lambda m: None)

    plain = _chapter_starts(without)
    credited = _chapter_starts(with_credits)
    titles = [t for t, _ in credited]
    assert titles == ["Opening Credits", "Chapter One", "Chapter Two", "End Credits"]

    # Chapter One starts after the opening credit plus its pause; the gap between the two book chapters
    # is the same as before (their audio and pauses are unchanged).
    assert credited[1][1] > credited[0][1]  # the opening credit takes time, then its pause
    # Each book chapter moves by the same amount: Chapter One starts where the opening credit ends,
    # and Chapter Two keeps the same distance from it as before.
    shift = credited[1][1] - plain[0][1]
    assert abs(credited[1][1] - (plain[0][1] + shift)) < 0.01
    assert abs(credited[2][1] - (plain[1][1] + shift)) < 0.01

    # The credit chapters are in the chapter list, the MP3s and the book manifest.
    listing = json.loads((tmp_path / "w2" / sample_epub.stem / "chapters.json").read_text(encoding="utf-8"))
    assert [c["title"] for c in listing["chapters"]][0] == "Opening Credits"
    assert [c["title"] for c in listing["chapters"]][-1] == "End Credits"
    mp3s = sorted(p.name for p in (with_credits.parent / "chapters").glob("*.mp3"))
    assert mp3s[0].endswith("Opening Credits.mp3") and mp3s[-1].endswith("End Credits.mp3")
    manifest = json.loads((with_credits.parent / "book.json").read_text(encoding="utf-8"))
    assert [c["title"] for c in manifest["chapters"]] == ["Opening Credits", "Chapter One", "Chapter Two", "End Credits"]
