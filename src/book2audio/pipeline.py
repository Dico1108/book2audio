"""The whole book2audio run, step by step. The CLI is a thin wrapper around build_audiobook()."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from . import cleanup_basic, cleanup_claude, extract_epub, extract_pdf
from .chapters import split_chapters
from .detect import InputKind, detect
from .models import Book
from .package import ChapterAudio, build_m4b, check_ffmpeg, wav_to_mp3
from .pronunciations import apply_pronunciations, load_pronunciations
from .timings import align_words
from .tts import SpokenWord, TTSEngine


@dataclass
class RunOptions:
    voice: str = "af_heart"
    no_claude: bool = False
    batch: bool = False
    pronunciations: Path = Path("pronunciations.txt")
    work_root: Path = Path("work")
    output_root: Path = Path("output")


def _safe_name(text: str, fallback: str = "book") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", text).strip(" ._")
    return cleaned[:100] or fallback


def _safe_title(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", text).strip()[:80] or "Chapter"


def _text_units(kind: InputKind, path: Path) -> list[str]:
    if kind == InputKind.PDF_TEXT:
        return extract_pdf.pdf_page_texts(path)
    # TXT: paragraphs are the units (blank-line separated)
    raw = path.read_text(encoding="utf-8", errors="replace")
    return [p for p in re.split(r"\n\s*\n", raw) if p.strip()]


def extract_book(input_path: Path, kind: InputKind, opts: RunOptions, work: Path, out: Path,
                 ask: Callable[[str], bool], log: Callable[[str], None]) -> Book:
    if kind == InputKind.EPUB:
        log("Reading EPUB table of contents and chapters...")
        return extract_epub.extract_epub(input_path)

    if kind == InputKind.TXT:
        title, author = input_path.stem, ""
    else:
        title, author = extract_pdf.pdf_metadata(input_path)

    notes: list[str] = []
    if kind == InputKind.PDF_SCANNED:
        if opts.no_claude:
            raise cleanup_claude.CleanupError(
                "This PDF has no text layer (it is a scan), so --no-claude cannot read it. "
                "Run without --no-claude to have Claude transcribe the pages."
            )
        log("Scanned PDF: sending page images to Claude for transcription and cleanup.")
        cleaned, notes = cleanup_claude.clean_scanned_pdf(
            input_path, extract_pdf.pdf_page_count(input_path), work,
            batch=opts.batch, ask=ask, log=log,
        )
    else:
        units = _text_units(kind, input_path)
        if opts.no_claude:
            log("Basic regex cleanup (no API calls)...")
            cleaned = cleanup_basic.clean("\n\n".join(units))
        else:
            log(f"Cleaning {len(units)} {'pages' if kind == InputKind.PDF_TEXT else 'paragraphs'} with Claude...")
            cleaned, notes = cleanup_claude.clean_text(
                units, work, batch=opts.batch, ask=ask, log=log,
            )

    work.mkdir(parents=True, exist_ok=True)
    (work / "cleaned.txt").write_text(cleaned, encoding="utf-8")
    out.mkdir(parents=True, exist_ok=True)
    review = "\n".join(notes) if notes else "No issues flagged."
    (out / "review.txt").write_text(review + "\n", encoding="utf-8")
    if notes:
        log(f"{len(notes)} chunk(s) flagged. See {out / 'review.txt'}")

    return Book(title=title, author=author, chapters=split_chapters(cleaned, title))


def _read_words(path: Path) -> list[SpokenWord]:
    return [SpokenWord(text, start, end) for text, start, end in json.loads(path.read_text(encoding="utf-8"))]


def synthesize_chapters(book: Book, engine: TTSEngine, voice: str, wav_dir: Path,
                        rules, log: Callable[[str], None]) -> tuple[list[ChapterAudio], list[list[SpokenWord]]]:
    """Generate one WAV per chapter, plus the time each spoken word starts and ends.

    Chapters with an existing WAV and word timings are skipped (resume). The file names include a
    hash of the spoken text and voice, so if the chapter text or the pronunciations change, the
    chapter is regenerated instead of reusing stale audio.
    """
    wav_dir.mkdir(parents=True, exist_ok=True)
    result: list[ChapterAudio] = []
    all_words: list[list[SpokenWord]] = []
    total = len(book.chapters)
    for number, chapter in enumerate(book.chapters, start=1):
        spoken = apply_pronunciations(f"{chapter.title}.\n\n{chapter.text}", rules)
        digest = hashlib.sha256(f"{voice}\n{spoken}".encode("utf-8")).hexdigest()[:12]
        wav = wav_dir / f"{number:03d}_{digest}.wav"
        words_file = wav.with_suffix(".words.json")
        label = f"[{number}/{total}] {chapter.title}"
        if wav.exists() and wav.stat().st_size > 0 and words_file.exists():
            log(f"{label}: already done, skipping")
            words = _read_words(words_file)
        else:
            log(f"{label}: generating audio...")
            if hasattr(engine, "synthesize_timed"):
                audio, words = engine.synthesize_timed(spoken, voice)
            else:
                audio, words = engine.synthesize(spoken, voice), []
            if audio.size == 0:
                raise RuntimeError(f"TTS produced no audio for chapter: {chapter.title}")
            tmp = wav.with_name(wav.name + ".part")
            sf.write(str(tmp), np.asarray(audio, dtype=np.float32), engine.sample_rate, format="WAV", subtype="PCM_16")
            tmp.replace(wav)  # atomic: a crash never leaves a half-written chapter behind
            words_tmp = words_file.with_name(words_file.name + ".part")
            words_tmp.write_text(json.dumps([[w.text, round(w.start, 3), round(w.end, 3)] for w in words]),
                                 encoding="utf-8")
            words_tmp.replace(words_file)
        result.append(ChapterAudio(title=chapter.title, wav=wav))
        all_words.append(words)
    return result, all_words


def build_audiobook(input_path: Path, engine: TTSEngine, opts: RunOptions,
                    ask: Callable[[str], bool], log: Callable[[str], None]) -> Path:
    """Run the full pipeline. Returns the path to the .m4b file."""
    check_ffmpeg()
    kind = detect(input_path)
    log(f"Input type: {kind.value}")

    name = _safe_name(input_path.stem)
    work = opts.work_root / name
    out = opts.output_root / name

    book = extract_book(input_path, kind, opts, work, out, ask, log)
    log(f"Book: {book.title}" + (f" by {book.author}" if book.author else "") + f" ({len(book.chapters)} chapters)")

    rules = load_pronunciations(opts.pronunciations)
    if rules:
        log(f"Using {len(rules)} pronunciation rule(s) from {opts.pronunciations}")

    chapters, spoken_words = synthesize_chapters(book, engine, opts.voice, work / "wav", rules, log)
    page_timings = [align_words(c.text.split(), words) for c, words in zip(book.chapters, spoken_words)]

    chapter_dir = out / "chapters"
    mp3s: list[ChapterAudio] = []
    mp3_names: list[str] = []
    for number, (chapter, audio) in enumerate(zip(book.chapters, chapters), start=1):
        # Always re-encode so an MP3 can never be older than the chapter audio it came from.
        mp3 = chapter_dir / f"{number:02d} - {_safe_title(chapter.title)}.mp3"
        wav_to_mp3(audio.wav, mp3, chapter.title, book.author, number)
        mp3s.append(ChapterAudio(title=chapter.title, wav=audio.wav))
        mp3_names.append(mp3.name)
    log(f"Per-chapter MP3s in {chapter_dir}")

    m4b = out / f"{_safe_title(book.title)}.m4b"
    log("Packaging chaptered .m4b...")
    build_m4b(mp3s, m4b, work, book.title, book.author)
    write_book_manifest(out, book, name, m4b.name, mp3_names, page_timings)
    log(f"Done: {m4b}")
    return m4b


def write_book_manifest(out: Path, book: Book, stem: str, m4b_name: str, mp3_names: list[str],
                        timings: list[list[tuple[float, float]]] | None = None) -> Path:
    """Save title, author, chapter text and word timings next to the audio, for the web app."""
    manifest = {
        "stem": stem,
        "title": book.title,
        "author": book.author,
        "m4b": m4b_name,
        "chapters": [
            {
                "number": number,
                "title": chapter.title,
                "mp3": f"chapters/{mp3_name}",
                "text": chapter.text,
                # words[i] is the i-th word of the text (split on whitespace); timings[i] is [start, end].
                "words": chapter.text.split(),
                "timings": [[round(s, 3), round(e, 3)] for s, e in (timings[number - 1] if timings else [])],
            }
            for number, (chapter, mp3_name) in enumerate(zip(book.chapters, mp3_names), start=1)
        ],
    }
    path = out / "book.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
