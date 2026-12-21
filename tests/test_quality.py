"""Size of the final files: quality settings, MP3 cover size and the sample rate after loudness."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from PIL import Image
from typer.testing import CliRunner

from book2audio import cover, loudness
from book2audio.package import ChapterAudio, build_m4b, get_quality, wav_to_mp3
from book2audio.pipeline import RunOptions, build_audiobook
from book2audio.web.server import app as web_cli

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


def _speechlike(path: Path, seconds: float = 8.0) -> Path:
    """Noise in syllable-length bursts: unlike a pure tone, its size depends on the bitrate."""
    n = int(24_000 * seconds)
    bursts = np.clip(np.sin(2 * np.pi * 3 * np.arange(n) / 24_000), 0, 1)
    noise = np.random.default_rng(0).normal(0, 0.05, n)
    sf.write(str(path), (noise * bursts).astype(np.float32), 24_000, subtype="PCM_16")
    return path


@needs_ffmpeg
def test_each_quality_step_makes_smaller_files(tmp_path):
    wav = _speechlike(tmp_path / "a.wav")
    mp3_sizes, m4b_sizes = [], []
    for quality in ("high", "standard", "small"):
        mp3, m4b = tmp_path / f"{quality}.mp3", tmp_path / f"{quality}.m4b"
        wav_to_mp3(wav, mp3, "T", "A", 1, quality=quality)
        build_m4b([ChapterAudio("T", wav)], m4b, tmp_path / "work", "T", "A", quality=quality)
        mp3_sizes.append(mp3.stat().st_size)
        m4b_sizes.append(m4b.stat().st_size)
    assert mp3_sizes[0] > mp3_sizes[1] > mp3_sizes[2]
    assert m4b_sizes[0] > m4b_sizes[1] > m4b_sizes[2]


def test_unknown_quality_is_refused():
    with pytest.raises(ValueError, match="high, standard, small"):
        get_quality("tiny")


@needs_ffmpeg
def test_unknown_quality_stops_before_any_voicing(sample_epub, fake_engine, tmp_path):
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w",
                      output_root=tmp_path / "o", quality="tiny")
    with pytest.raises(ValueError):
        build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)
    assert fake_engine.calls == []


@needs_ffmpeg
def test_web_server_refuses_an_unknown_quality():
    result = CliRunner().invoke(web_cli, ["--quality", "tiny"])
    assert result.exit_code == 1


@needs_ffmpeg
def test_loudness_keeps_the_sample_rate_when_a_peak_leaves_no_room(tmp_path):
    # Quiet speech with one loud click: the needed gain would push the click over the peak ceiling, so
    # loudnorm uses its dynamic mode, which outputs 192 kHz unless told otherwise.
    wav = _speechlike(tmp_path / "a.wav")
    audio, rate = sf.read(str(wav))
    audio[50_000:50_020] = 0.9
    sf.write(str(wav), audio, rate, subtype="PCM_16")
    [out] = loudness.normalize_book([wav], tmp_path / "work", lambda m: None)
    before, after = sf.info(str(wav)), sf.info(str(out))
    assert after.samplerate == before.samplerate
    assert abs(after.frames - before.frames) <= 2


@needs_ffmpeg
def test_mp3s_carry_a_small_cover_and_the_m4b_keeps_the_full_one(sample_epub, fake_engine, tmp_path):
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        pytest.skip("ffprobe is not installed")
    opts = RunOptions(pronunciations=tmp_path / "none.txt", work_root=tmp_path / "w", output_root=tmp_path / "o")
    m4b = build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)

    def cover_width(path: Path) -> int:
        streams = json.loads(subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v", "-show_streams", "-of", "json", str(path)],
            capture_output=True, text=True, check=True).stdout)["streams"]
        return streams[0]["width"]

    assert cover_width(m4b) == cover.COVER_SIZE
    mp3s = list((m4b.parent / "chapters").glob("*.mp3"))
    assert mp3s and all(cover_width(p) == cover.MP3_COVER_SIZE for p in mp3s)
    with Image.open(io.BytesIO((m4b.parent / "cover.jpg").read_bytes())) as saved:
        assert saved.width == cover.COVER_SIZE
