"""ffmpeg steps: per-chapter MP3s and one chaptered .m4b audiobook."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf


@dataclass(frozen=True)
class AudioQuality:
    """How hard the final files are compressed."""

    aac_bitrate: str  # .m4b: AAC bitrate (ffmpeg -b:a)
    mp3_vbr: int      # chapter MP3s: LAME VBR level (ffmpeg -qscale:a), 0 is the largest


# Tuned for the voice's format: one speaker, mono, 24 kHz.
QUALITIES = {
    "high": AudioQuality("96k", 4),
    "standard": AudioQuality("64k", 6),
    "small": AudioQuality("48k", 7),
}
DEFAULT_QUALITY = "standard"


def get_quality(name: str) -> AudioQuality:
    try:
        return QUALITIES[name]
    except KeyError:
        raise ValueError(f"Unknown quality {name!r}. Choose one of: {', '.join(QUALITIES)}.") from None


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


def make_silence(path: Path, seconds: float, sample_rate: int, channels: int = 1) -> Path:
    """A silent WAV made by ffmpeg (anullsrc), in the same format as the voice, so it joins cleanly.

    The file is created once and reused; its name holds the length, rate and channel count.
    """
    if path.exists() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    layout = "mono" if channels == 1 else "stereo"
    tmp = path.with_name(path.stem + ".part.wav")
    _run([
        "-f", "lavfi", "-i", f"anullsrc=r={sample_rate}:cl={layout}",
        "-t", f"{seconds:.3f}", "-c:a", "pcm_s16le", str(tmp),
    ])
    tmp.replace(path)
    return path


def _metadata_args(title: str, album: str, author: str, narrator: str, year: str,
                   genre: str, description: str) -> list[str]:
    """ffmpeg -metadata pairs for the tags audiobook apps read."""
    pairs = {
        "title": title, "album": album, "artist": author, "album_artist": author,
        "composer": narrator, "date": year, "genre": genre, "comment": description,
    }
    args: list[str] = []
    for key, value in pairs.items():
        if value:
            args += ["-metadata", f"{key}={value}"]
    return args


def wav_to_mp3(wav: Path, mp3: Path, title: str, author: str, track: int, *,
               album: str = "", narrator: str = "", year: str = "", genre: str = "",
               description: str = "", cover: Path | None = None,
               quality: str = DEFAULT_QUALITY) -> None:
    mp3.parent.mkdir(parents=True, exist_ok=True)
    args = ["-i", str(wav)]
    if cover is not None:
        args += ["-i", str(cover), "-map", "0:a", "-map", "1:v",
                 "-c:v", "copy", "-disposition:v", "attached_pic"]
    args += ["-codec:a", "libmp3lame", "-qscale:a", str(get_quality(quality).mp3_vbr)]
    args += _metadata_args(title, album or title, author, narrator, year, genre, description)
    args += ["-metadata", f"track={track}", "-id3v2_version", "3", str(mp3)]
    _run(args)


@dataclass
class ChapterAudio:
    title: str
    wav: Path


def _escape_meta(value: str) -> str:
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def _concat_list_line(path: Path) -> str:
    escaped = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{escaped}'"


def build_m4b(chapters: list[ChapterAudio], out: Path, work_dir: Path, title: str, author: str, *,
              gap_seconds: float = 0.0, narrator: str = "", year: str = "", genre: str = "",
              description: str = "", cover: Path | None = None,
              quality: str = DEFAULT_QUALITY) -> None:
    """Join chapter WAVs into one AAC .m4b with chapter markers, tags and an attached cover.

    gap_seconds of silence go between chapters. The chapter markers are timed from the audio
    as it is joined, silence included, so each marker lands on its chapter's first word.
    """
    if not chapters:
        raise ValueError("No chapters to package")
    work_dir.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)

    first = sf.info(str(chapters[0].wav))
    gap = None
    if gap_seconds > 0:
        gap = make_silence(work_dir / "silence" / f"gap_{int(round(gap_seconds * 1000))}ms_"
                           f"{first.samplerate}hz_{first.channels}ch.wav",
                           gap_seconds, first.samplerate, first.channels)

    concat_lines: list[str] = []
    lines = [";FFMETADATA1", f"title={_escape_meta(title)}", f"album={_escape_meta(title)}",
             f"artist={_escape_meta(author)}", f"album_artist={_escape_meta(author)}"]
    for key, value in (("composer", narrator), ("date", year), ("genre", genre), ("comment", description)):
        if value:
            lines.append(f"{key}={_escape_meta(value)}")
    start_ms = 0
    for index, chapter in enumerate(chapters):
        if index and gap is not None:
            concat_lines.append(_concat_list_line(gap))
            start_ms += int(round(gap_seconds * 1000))
        info = sf.info(str(chapter.wav))
        length_ms = int(round(info.frames / info.samplerate * 1000))
        concat_lines.append(_concat_list_line(chapter.wav))
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start_ms}",
            f"END={start_ms + length_ms}",
            f"title={_escape_meta(chapter.title)}",
        ]
        start_ms += length_ms

    concat_file = work_dir / "concat.txt"
    concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
    meta_file = work_dir / "chapters.ffmetadata"
    meta_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    args = ["-f", "concat", "-safe", "0", "-i", str(concat_file), "-i", str(meta_file)]
    if cover is not None:
        args += ["-i", str(cover)]
    args += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
             "-c:a", "aac", "-b:a", get_quality(quality).aac_bitrate]
    if cover is not None:
        args += ["-map", "2:v", "-c:v", "copy", "-disposition:v", "attached_pic"]
    args += ["-movflags", "+faststart", "-f", "ipod", str(out)]
    _run(args)
