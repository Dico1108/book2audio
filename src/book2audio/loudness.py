"""Loudness: one measurement for the whole book, then the same gain applied to every chapter.

The book is measured once (ffmpeg loudnorm, pass 1). Each chapter WAV is then given the same
linear gain (loudnorm with linear=true, pass 2). A linear gain keeps the voice's own dynamics and
does not change any length, so chapter markers and word timings stay exactly where they were.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import soundfile as sf

TARGET_I = -19.0   # integrated loudness, LUFS
TARGET_TP = -3.0   # true peak ceiling, dBTP
TARGET_LRA = 11.0  # loudness range, LU
_LOUDNORM = f"loudnorm=I={TARGET_I}:TP={TARGET_TP}:LRA={TARGET_LRA}"
_JSON_BLOCK = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}")


def _ffmpeg(args: list[str]) -> str:
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info", *args],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.strip()[-300:] or 'unknown error'}")
    return result.stderr


def measure_book(chapter_wavs: list[Path], work: Path) -> dict[str, str]:
    """Measure the loudness of all the chapter audio together (pass 1). Nothing is written."""
    work.mkdir(parents=True, exist_ok=True)
    listing = work / "loudness_measure.txt"
    listing.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in chapter_wavs) + "\n",
                       encoding="utf-8")
    stderr = _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(listing),
                      "-af", f"{_LOUDNORM}:print_format=json", "-f", "null", "-"])
    blocks = _JSON_BLOCK.findall(stderr)
    if not blocks:
        raise RuntimeError("ffmpeg did not report the book's loudness")
    return json.loads(blocks[-1])


def apply_gain(src: Path, dst: Path, measured: dict[str, str]) -> None:
    """Write src with the book's measured gain applied (pass 2, linear: one constant gain)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part.wav")
    # When a peak leaves no room for a linear gain, loudnorm switches to its dynamic mode, which outputs
    # 192 kHz. Keep the voice's own rate, or every file made from this one is larger for no benefit.
    rate = sf.info(str(src)).samplerate
    _ffmpeg(["-y", "-i", str(src), "-af",
             f"{_LOUDNORM}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
             f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
             f":offset={measured['target_offset']}:linear=true:print_format=summary",
             "-ar", str(rate), "-c:a", "pcm_s16le", str(tmp)])
    tmp.replace(dst)


def normalize_book(chapter_wavs: list[Path], work: Path,
                   log: Callable[[str], None]) -> list[Path]:
    """Measure the book once, then return normalized copies of every chapter WAV (same order)."""
    measured = measure_book(chapter_wavs, work)
    log(f"Loudness before: {float(measured['input_i']):.1f} LUFS, peak {float(measured['input_tp']):.1f} dBTP. "
        f"Target {TARGET_I:.0f} LUFS.")
    out_dir = work / "normalized"
    normalized: list[Path] = []
    for wav in chapter_wavs:
        dst = out_dir / wav.name
        apply_gain(wav, dst, measured)
        normalized.append(dst)
    return normalized
