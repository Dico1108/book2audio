"""ffmpeg steps: per-chapter MP3s and one chaptered .m4b audiobook."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf


class MissingFFmpeg(RuntimeError):
    pass


def install_hint() -> str:
    system = platform.system()
    if system == "Windows":
        return "Install it with:  winget install --id Gyan.FFmpeg -e   (then open a new terminal)"
    if system == "Darwin":
        return "Install it with Homebrew:  brew install ffmpeg"
    return "Install it with your package manager, e.g.:  sudo apt install ffmpeg   (or: sudo dnf install ffmpeg)"


def check_ffmpeg() -> str:
    """Return the ffmpeg path, or raise MissingFFmpeg with install instructions."""
    found = shutil.which("ffmpeg")
    if not found:
        raise MissingFFmpeg("ffmpeg was not found on your PATH. " + install_hint())
    return found


def _run(args: list[str]) -> None:
    result = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.strip() or 'unknown error'}")


def wav_to_mp3(wav: Path, mp3: Path, title: str, author: str, track: int) -> None:
    mp3.parent.mkdir(parents=True, exist_ok=True)
    _run([
        "-i", str(wav),
        "-codec:a", "libmp3lame", "-qscale:a", "4",
        "-metadata", f"title={title}",
        "-metadata", f"artist={author}",
        "-metadata", f"track={track}",
        str(mp3),
    ])


@dataclass
class ChapterAudio:
    title: str
    wav: Path


def _escape_meta(value: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def _concat_list_line(path: Path) -> str:
    escaped = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{escaped}'"


def build_m4b(chapters: list[ChapterAudio], out: Path, work_dir: Path, title: str, author: str) -> None:
    """Join chapter WAVs into one AAC .m4b with chapter markers and title/author metadata."""
    if not chapters:
        raise ValueError("No chapters to package")
    work_dir.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)

    concat_file = work_dir / "concat.txt"
    concat_file.write_text("\n".join(_concat_list_line(c.wav) for c in chapters) + "\n", encoding="utf-8")

    lines = [";FFMETADATA1", f"title={_escape_meta(title)}", f"artist={_escape_meta(author)}"]
    start_ms = 0
    for chapter in chapters:
        info = sf.info(str(chapter.wav))
        length_ms = int(round(info.frames / info.samplerate * 1000))
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start_ms}",
            f"END={start_ms + length_ms}",
            f"title={_escape_meta(chapter.title)}",
        ]
        start_ms += length_ms
    meta_file = work_dir / "chapters.ffmetadata"
    meta_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    _run([
        "-f", "concat", "-safe", "0", "-i", str(concat_file),
        "-i", str(meta_file),
        "-map_metadata", "1", "-map_chapters", "1",
        "-vn", "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+faststart",
        "-f", "ipod",
        str(out),
    ])
