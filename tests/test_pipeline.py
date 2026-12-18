"""End-to-end pipeline tests. They use a fake TTS engine and skip ffmpeg-dependent steps if ffmpeg is missing."""

import shutil
from pathlib import Path

import pytest

from book2audio.pipeline import RunOptions, build_audiobook

HAS_FFMPEG = shutil.which("ffmpeg") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")


def _opts(tmp_path: Path, **kw) -> RunOptions:
    return RunOptions(
        no_claude=True,
        pronunciations=tmp_path / "none.txt",
        work_root=tmp_path / "work",
        output_root=tmp_path / "output",
        **{"credits": False, **kw},  # credit chapters have their own tests; these check the book's chapters
    )


@needs_ffmpeg
def test_epub_to_m4b_with_chapters(sample_epub, fake_engine, tmp_path):
    logs: list[str] = []
    m4b = build_audiobook(sample_epub, fake_engine, _opts(tmp_path), lambda q: True, logs.append)

    assert m4b.exists() and m4b.stat().st_size > 1000
    assert m4b.suffix == ".m4b"
    out_dir = m4b.parent
    mp3s = sorted((out_dir / "chapters").glob("*.mp3"))
    assert [p.name for p in mp3s] == ["01 - Chapter One.mp3", "02 - Chapter Two.mp3"]
    # Per chapter: the spoken title, then the body.
    assert len(fake_engine.calls) == 4
    assert fake_engine.calls[0] == "Chapter One."


@needs_ffmpeg
def test_rerun_resumes_without_regenerating(sample_epub, fake_engine, tmp_path):
    opts = _opts(tmp_path)
    build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)
    first_calls = len(fake_engine.calls)

    logs: list[str] = []
    build_audiobook(sample_epub, fake_engine, opts, lambda q: True, logs.append)
    assert len(fake_engine.calls) == first_calls  # nothing re-synthesized
    assert any("already done, skipping" in line for line in logs)


@needs_ffmpeg
def test_interrupted_run_resumes_from_missing_chapter(sample_epub, fake_engine, tmp_path):
    opts = _opts(tmp_path)
    build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)
    wav_dir = tmp_path / "work" / sample_epub.stem / "wav"
    (wav,) = wav_dir.glob("002_*.wav")
    wav.unlink()  # pretend the run died during chapter 2 ...
    for part in (wav_dir / "parts").glob("*"):
        part.unlink()  # ... before any of its parts were saved
    before = len(fake_engine.calls)
    build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)
    assert len(fake_engine.calls) == before + 2  # chapter 2's title and body


@needs_ffmpeg
def test_changed_chapter_text_is_regenerated_not_reused(sample_epub, fake_engine, tmp_path):
    opts = _opts(tmp_path)
    build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)
    wav_dir = tmp_path / "work" / sample_epub.stem / "wav"
    before = sorted(p.name for p in wav_dir.glob("*.wav"))

    # Change the pronunciation rules: spoken text changes, so the old WAVs must not be reused.
    pron = tmp_path / "pron.txt"
    pron.write_text("Chapter = Chapter\nmorning = mourning\n", encoding="utf-8")
    opts.pronunciations = pron
    build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)
    after = sorted(p.name for p in wav_dir.glob("*.wav"))
    assert set(after) - set(before)  # new audio files were generated


def test_text_pdf_no_claude_runs_offline(text_pdf, fake_engine, tmp_path):
    m4b = build_audiobook(text_pdf, fake_engine, _opts(tmp_path), lambda q: True, lambda m: None)
    assert m4b.exists()
    review = (m4b.parent / "review.txt").read_text(encoding="utf-8")
    assert "No issues flagged" in review


def test_scanned_pdf_without_claude_gives_clear_error(scanned_pdf, fake_engine, tmp_path, monkeypatch):
    from book2audio.cleanup_claude import CleanupError

    # This test is about the scan check, not ffmpeg, so skip the ffmpeg startup check.
    monkeypatch.setattr("book2audio.pipeline.check_ffmpeg", lambda: "ffmpeg")
    with pytest.raises(CleanupError, match="no text layer"):
        build_audiobook(scanned_pdf, fake_engine, _opts(tmp_path), lambda q: True, lambda m: None)
