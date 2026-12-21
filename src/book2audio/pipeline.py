"""The whole book2audio run, step by step. The CLI is a thin wrapper around build_audiobook()."""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import pickle
import re
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import soundfile as sf

from . import cleanup_basic, cleanup_claude, cover, extract_epub, extract_pdf
from .chapters import split_chapters, take_book_line
from .detect import InputKind, detect
from . import loudness
from .metadata import BookMetadata, credit_texts, resolve_metadata
from .models import Book, Chapter
from .package import (
    DEFAULT_QUALITY,
    ChapterAudio,
    build_m4b,
    check_ffmpeg,
    get_quality,
    make_silence,
    wav_to_mp3,
)
from .pronunciations import apply_pronunciations, load_pronunciations
from .timings import align_words
from .tts import SpokenWord, TTSEngine

DEFAULT_CHAPTER_PAUSE = 2.0  # seconds of silence between chapters in the .m4b
DEFAULT_TITLE_PAUSE = 1.0    # seconds of silence after a spoken chapter title


@dataclass
class RunOptions:
    voice: str = "bf_emma"
    no_claude: bool = True  # free and offline by default; Claude is used only when asked for
    batch: bool = False
    pronunciations: Path = Path("pronunciations.txt")
    work_root: Path = Path("work")
    output_root: Path = Path("output")
    chapter_jobs: int = 2  # chapters rendered at the same time; the CPU threads are shared between them
    speak_titles: bool = True                      # read each chapter title aloud at its start
    title_pause: float = DEFAULT_TITLE_PAUSE       # silence after a spoken title, seconds
    chapter_pause: float = DEFAULT_CHAPTER_PAUSE   # silence between chapters in the .m4b, seconds
    cover: Path | None = None                      # --cover: use this picture for the cover
    normalize: bool = True                         # one loudness level for the whole book
    quality: str = DEFAULT_QUALITY                 # size of the final files: high, standard or small
    credits: bool = True                           # spoken opening and end credit chapters
    # Book details typed on the command line: title, author, narrator, year, description, genre.
    metadata: dict[str, str | None] = field(default_factory=dict)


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
        extra: dict[str, str] = {}
    else:
        title, author = extract_pdf.pdf_metadata(input_path)
        extra = extract_pdf.pdf_extra_metadata(input_path)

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

    # Claude may have read the title and author off the title page. The PDF's own metadata wins;
    # Claude fills in only what is missing (no title, or only the title made from the filename).
    found, cleaned = take_book_line(cleaned)
    if found:
        found_title, found_author = found
        if found_title and title in {input_path.stem, _filename_title(input_path)}:
            title = found_title
        if found_author and not author:
            author = found_author

    return Book(title=title, author=author, chapters=split_chapters(cleaned, title),
                year=extra.get("year", ""), description=extra.get("description", ""))


def _filename_title(path: Path) -> str:
    """The title made from a file name, as pdf_metadata() does when a PDF has no title."""
    return path.stem.replace("_", " ").replace("-", " ").strip()


def _read_words(path: Path) -> list[SpokenWord]:
    return [SpokenWord(text, start, end) for text, start, end in json.loads(path.read_text(encoding="utf-8"))]


# Long chapters are voiced in parts of about this many characters. Each part is saved when it is
# done, so a crash loses at most one part, and parallel workers get evenly sized pieces.
MAX_PART_CHARS = 15_000


def _fit(paragraph: str, limit: int) -> Iterator[str]:
    """Pieces of one paragraph, each at most `limit` characters, broken at sentences, then words."""
    if len(paragraph) <= limit:
        yield paragraph
        return
    for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
        if len(sentence) <= limit:
            yield sentence
            continue
        current = ""
        for word in sentence.split():
            if current and len(current) + 1 + len(word) > limit:
                yield current
                current = word
            else:
                current = f"{current} {word}" if current else word
        if current:
            yield current


def split_for_voicing(text: str, limit: int | None = None) -> list[str]:
    """Cut text into parts of at most `limit` characters, keeping paragraph and sentence breaks.

    Text that already fits comes back as a single part, unchanged.
    """
    limit = limit or MAX_PART_CHARS
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not paragraph:
            continue
        separator = "\n\n"  # a new paragraph gets a real pause; a sentence continuation does not
        for piece in _fit(paragraph, limit):
            if not current:
                current = piece
            elif len(current) + len(separator) + len(piece) <= limit:
                current += separator + piece
            else:
                parts.append(current)
                current = piece
            separator = " "
    if current:
        parts.append(current)
    return parts


# Voicing speed in characters per second, used until this run has measured its own.
DEFAULT_CHARS_PER_SECOND = 80.0
MEASURE_AFTER_SECONDS = 10.0  # do not trust the measured speed before this much time has passed


class VoiceClock:
    """Counts characters voiced and estimates the time left, from the speed of this run."""

    def __init__(self, chars_total: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.chars_total = chars_total
        self.chars_done = 0
        self._clock = clock
        self._started = clock()

    def add(self, chars: int) -> None:
        self.chars_done += chars

    def percent(self) -> int:
        if self.chars_total <= 0:
            return 100
        return min(100, int(100 * self.chars_done / self.chars_total))

    def eta_seconds(self) -> float:
        elapsed = self._clock() - self._started
        if self.chars_done and elapsed >= MEASURE_AFTER_SECONDS:
            rate = self.chars_done / elapsed
        else:
            rate = DEFAULT_CHARS_PER_SECOND
        return max(self.chars_total - self.chars_done, 0) / rate


def format_duration(seconds: float) -> str:
    """Rough, human wording for a time estimate, e.g. 'about 12 min' or 'about 2 h 5 min'."""
    minutes = round(seconds / 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"about {minutes} min"
    return f"about {minutes // 60} h {minutes % 60} min"


@dataclass(frozen=True)
class _Part:
    number: int          # 1-based chapter number
    part: int            # 0-based part of the body; -1 for the spoken title
    parts: int           # how many body parts the chapter has
    title: str
    spoken: str          # text after pronunciation rules
    wav: Path
    words_file: Path
    pause_after: float = 0.0  # silence after this part, seconds (the pause after a spoken title)

    @property
    def key(self) -> tuple[int, int]:
        return (self.number, self.part)

    @property
    def label(self) -> str:
        if self.part < 0:
            return f"{self.title} (title)"
        return self.title if self.parts == 1 else f"{self.title} (part {self.part + 1} of {self.parts})"


def _drop_repeated_title(text: str, title: str) -> str:
    """Remove a first paragraph that only repeats the chapter title (a heading), so it is not read twice."""
    def key(value: str) -> str:
        return re.sub(r"[\W_]+", "", value.lower())

    first, sep, rest = text.partition("\n\n")
    if sep and key(first) and key(first) == key(title):
        return rest.lstrip()
    return text


def _render_part(engine: TTSEngine, part: _Part, voice: str,
                 on_chars: Callable[[int], None] | None = None) -> list[SpokenWord]:
    """Write one part's WAV and word timings. Both files are written atomically.

    on_chars is called with characters voiced as they are done, if the engine reports progress.
    """
    if getattr(engine, "reports_progress", False) and on_chars is not None:
        audio, words = engine.synthesize_timed(part.spoken, voice, on_progress=on_chars)
    elif hasattr(engine, "synthesize_timed"):
        audio, words = engine.synthesize_timed(part.spoken, voice)
    else:
        audio, words = engine.synthesize(part.spoken, voice), []
    if audio.size == 0:
        raise RuntimeError(f"TTS produced no audio for: {part.label}")
    tmp = part.wav.with_name(part.wav.name + ".part")
    sf.write(str(tmp), np.asarray(audio, dtype=np.float32), engine.sample_rate, format="WAV", subtype="PCM_16")
    tmp.replace(part.wav)  # atomic: a crash never leaves a half-written part behind
    _write_words(part.words_file, words)
    return words


def _write_words(path: Path, words: list[SpokenWord]) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps([[w.text, round(w.start, 3), round(w.end, 3)] for w in words]), encoding="utf-8")
    tmp.replace(path)


def _assemble(parts: list[_Part], wav: Path, words_file: Path) -> list[SpokenWord]:
    """Join a chapter's part WAVs into one chapter WAV, shifting each part's word times to match."""
    pieces: list[np.ndarray] = []
    words: list[SpokenWord] = []
    rate = None
    offset = 0.0  # seconds of audio joined so far
    for part in parts:
        audio, rate = sf.read(str(part.wav), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        words.extend(SpokenWord(w.text, w.start + offset, w.end + offset) for w in _read_words(part.words_file))
        pieces.append(audio)
        offset += len(audio) / rate
        if part.pause_after > 0:
            # Silence from ffmpeg, in the voice's own sample rate, so the join is clean.
            silence_file = make_silence(wav.parent / "silence" / f"pause_{int(round(part.pause_after * 1000))}ms_"
                                        f"{rate}hz_1ch.wav", part.pause_after, rate)
            silence, _ = sf.read(str(silence_file), dtype="float32")
            pieces.append(silence)
            offset += len(silence) / rate
    tmp = wav.with_name(wav.name + ".part")
    sf.write(str(tmp), np.concatenate(pieces), rate, format="WAV", subtype="PCM_16")
    tmp.replace(wav)
    _write_words(words_file, words)
    return words


# Worker processes for parallel voicing. Each one builds its own engine once, then renders parts.
_worker_engine: TTSEngine | None = None


def _start_worker(engine_factory: Callable[[], TTSEngine], threads: int) -> None:
    global _worker_engine
    try:
        import torch  # the CPU thread count is per process, so each worker sets its own share

        torch.set_num_threads(threads)
    except ImportError:
        pass
    _worker_engine = engine_factory()


def _render_in_worker(part: _Part, voice: str) -> list[SpokenWord]:
    assert _worker_engine is not None, "worker engine was not started"
    return _render_part(_worker_engine, part, voice)


def _can_send(factory: Callable[[], TTSEngine]) -> bool:
    """Worker processes receive the factory by pickling it; lambdas and local functions cannot be pickled."""
    try:
        pickle.dumps(factory)
    except Exception:
        return False
    return True


def _render_parallel(parts: list[_Part], voice: str, engine_factory: Callable[[], TTSEngine],
                     jobs: int, log: Callable[[str], None], total: int,
                     on_done: Callable[[_Part], None]) -> None:
    """Render parts in separate processes, `jobs` at a time, sharing the CPU cores between them."""
    workers = min(jobs, len(parts))
    threads = max(1, (os.cpu_count() or 1) // workers)
    context = multiprocessing.get_context("spawn")  # the only start method available on Windows
    with ProcessPoolExecutor(max_workers=workers, mp_context=context,
                             initializer=_start_worker, initargs=(engine_factory, threads)) as pool:
        futures = {}
        try:
            for part in parts:
                log(f"[{part.number}/{total}] {part.label}: generating audio...")
                futures[pool.submit(_render_in_worker, part, voice)] = part
            for future in as_completed(futures):
                part = futures[future]
                future.result()  # re-raises a worker's error
                log(f"[{part.number}/{total}] {part.label}: done")
                on_done(part)
        except BaseException:
            for future in futures:
                future.cancel()  # parts not started yet are dropped; finished parts are kept for resume
            raise


def synthesize_chapters(book: Book, engine: TTSEngine, voice: str, wav_dir: Path,
                        rules, log: Callable[[str], None], jobs: int = 1,
                        engine_factory: Callable[[], TTSEngine] | None = None,
                        progress: Callable[[dict], None] | None = None,
                        speak_titles: bool = True,
                        title_pause: float = DEFAULT_TITLE_PAUSE,
                        ) -> tuple[list[ChapterAudio], list[list[SpokenWord]]]:
    """Generate one WAV per chapter, plus the time each spoken word starts and ends.

    Long chapters are voiced in parts (see MAX_PART_CHARS). Each part is saved as soon as it is
    voiced, and the parts are joined into the chapter WAV at the end.

    Chapters with an existing WAV and word timings are skipped (resume). The file names include a
    hash of the spoken text and voice, so if the chapter text or the pronunciations change, the
    chapter is regenerated instead of reusing stale audio.

    With jobs > 1 and an engine_factory, pending parts are rendered in that many separate
    processes at once. Without them, parts are rendered one after another with `engine`.
    """
    parts_dir = wav_dir / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)  # also creates wav_dir
    total = len(book.chapters)
    chapter_parts: dict[int, list[_Part]] = {}  # the parts of each chapter, in order
    finals: dict[int, _Part] = {}               # the joined chapter WAV each chapter ends with
    for number, chapter in enumerate(book.chapters, start=1):
        # Each chapter is: [title, then a pause] (if spoken), then the body in parts.
        body = [p for p in split_for_voicing(apply_pronunciations(_drop_repeated_title(chapter.text, chapter.title),
                                                                  rules)) if p.strip()]
        title_part = (apply_pronunciations(f"{chapter.title}.", rules), title_pause) if speak_titles else None
        all_text = "\n".join(([title_part[0]] if title_part else []) + body)
        digest = hashlib.sha256(
            f"{voice}\n{speak_titles}\n{title_pause}\n{all_text}".encode("utf-8")).hexdigest()[:12]
        wav = wav_dir / f"{number:03d}_{digest}.wav"
        finals[number] = _Part(number, 0, 1, chapter.title, all_text, wav, wav.with_suffix(".words.json"))
        chapter_parts[number] = []
        if title_part is not None:
            title_wav = parts_dir / f"{digest}_title.wav"
            chapter_parts[number].append(_Part(number, -1, len(body), chapter.title, title_part[0],
                                               title_wav, title_wav.with_suffix(".words.json"),
                                               pause_after=title_part[1]))
        for index, piece in enumerate(body):
            part_wav = parts_dir / f"{digest}_{index:02d}.wav"
            chapter_parts[number].append(
                _Part(number, index, len(body), chapter.title, piece, part_wav, part_wav.with_suffix(".words.json")))

    def is_saved(part: _Part) -> bool:
        return part.wav.exists() and part.wav.stat().st_size > 0 and part.words_file.exists()

    words_by_number: dict[int, list[SpokenWord]] = {}
    finished: dict[int, bool] = {}
    pending: list[_Part] = []
    for number in range(1, total + 1):
        final = finals[number]
        if is_saved(final):
            log(f"[{number}/{total}] {final.title}: already done, skipping")
            words_by_number[number] = _read_words(final.words_file)
            finished[number] = True
        else:
            finished[number] = False
            pending.extend(p for p in chapter_parts[number] if not is_saved(p))

    clock = VoiceClock(sum(len(p.spoken) for p in pending))
    if pending:
        log(f"Voicing {len(pending)} part(s), {clock.chars_total:,} characters: "
            f"{format_duration(clock.eta_seconds())} at the default speed.")

    def report(chapter: int) -> None:
        if progress is not None:
            progress({
                "phase": "voicing", "chapter": chapter, "chapters": total,
                "chars_done": clock.chars_done, "chars_total": clock.chars_total,
                "percent": clock.percent(), "eta_seconds": round(clock.eta_seconds()),
            })

    def finish_ready_chapters() -> None:
        """Join a chapter's parts once every part of it exists."""
        for number in range(1, total + 1):
            if finished[number]:
                continue
            parts = chapter_parts[number]
            if all(is_saved(p) for p in parts):
                final = finals[number]
                words_by_number[number] = _assemble(parts, final.wav, final.words_file)
                finished[number] = True

    report(pending[0].number if pending else total)

    parallel = pending and jobs > 1 and len(pending) > 1
    if parallel and engine_factory is not None and not _can_send(engine_factory):
        log("Parts will be voiced one at a time: the voice engine cannot be started in worker processes.")
        parallel = False
    if parallel and engine_factory is not None:
        def part_done(part: _Part) -> None:
            clock.add(len(part.spoken))  # worker progress is per part in parallel mode
            report(part.number)
            finish_ready_chapters()

        _render_parallel(pending, voice, engine_factory, jobs, log, total, part_done)
    else:
        reports = getattr(engine, "reports_progress", False)
        for part in pending:
            log(f"[{part.number}/{total}] {part.label}: generating audio...")

            def voiced(chars: int, number: int = part.number) -> None:
                clock.add(chars)
                report(number)

            _render_part(engine, part, voice, voiced if reports else None)
            if not reports:
                clock.add(len(part.spoken))
                report(part.number)
            finish_ready_chapters()

    finish_ready_chapters()
    result = [ChapterAudio(title=chapter.title, wav=finals[number].wav)
              for number, chapter in enumerate(book.chapters, start=1)]
    all_words = [words_by_number[number] for number in range(1, total + 1)]
    return result, all_words


def write_chapter_list(work: Path, book: Book, speak_titles: bool) -> Path:
    """Save the chapters found (number, title, length) as work/<book>/chapters.json, before any voicing."""
    work.mkdir(parents=True, exist_ok=True)
    data = {
        "title": book.title,
        "author": book.author,
        "speak_titles": speak_titles,
        "chapters": [
            {"number": number, "title": chapter.title, "words": len(chapter.text.split())}
            for number, chapter in enumerate(book.chapters, start=1)
        ],
    }
    path = work / "chapters.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def build_audiobook(input_path: Path, engine: TTSEngine, opts: RunOptions,
                    ask: Callable[[str], bool], log: Callable[[str], None],
                    engine_factory: Callable[[], TTSEngine] | None = None,
                    progress: Callable[[dict], None] | None = None) -> Path:
    """Run the full pipeline. Returns the path to the .m4b file."""
    check_ffmpeg()
    get_quality(opts.quality)  # an unknown name should fail now, not after hours of voicing
    kind = detect(input_path)
    log(f"Input type: {kind.value}")

    name = _safe_name(input_path.stem)
    work = opts.work_root / name
    out = opts.output_root / name

    book = extract_book(input_path, kind, opts, work, out, ask, log)
    log(f"Book: {book.title}" + (f" by {book.author}" if book.author else "") + f" ({len(book.chapters)} chapters)")

    meta = resolve_metadata(book, input_path, opts.voice, opts.metadata)
    book.title, book.author = meta.title, meta.author
    book.narrator, book.year, book.genre, book.description = meta.narrator, meta.year, meta.genre, meta.description
    log(f"Details: title {meta.title!r}, author {meta.author or '-'}, narrator {meta.narrator}"
        + (f", year {meta.year}" if meta.year else "") + (f", genre {meta.genre}" if meta.genre else ""))

    if opts.credits:
        opening, closing = credit_texts(meta)
        book.chapters.insert(0, Chapter(title="Opening Credits", text=opening))
        book.chapters.append(Chapter(title="End Credits", text=closing))

    list_file = write_chapter_list(work, book, speak_titles=opts.speak_titles)
    log("Chapters found (check these before the audio is made; saved to " + str(list_file) + "):")
    for number, chapter in enumerate(book.chapters, start=1):
        log(f"  {number:>3}. {chapter.title}  ({len(chapter.text.split()):,} words)")

    cover_bytes = cover.find_cover(
        input_path, meta.title, meta.author,
        cover_flag=opts.cover,
        epub_cover=book.cover_image,
        pdf_first_page=(lambda: extract_pdf.render_pages_png(input_path, [0], dpi=110)[0])
        if kind in (InputKind.PDF_TEXT, InputKind.PDF_SCANNED) else None,
    )
    out.mkdir(parents=True, exist_ok=True)
    cover_path = out / "cover.jpg"
    cover_path.write_bytes(cover_bytes)
    mp3_cover = work / "cover_mp3.jpg"
    mp3_cover.parent.mkdir(parents=True, exist_ok=True)
    mp3_cover.write_bytes(cover.normalize_cover(cover_bytes, cover.MP3_COVER_SIZE))
    log(f"Cover: {cover_path}")

    rules = load_pronunciations(opts.pronunciations)
    if rules:
        log(f"Using {len(rules)} pronunciation rule(s) from {opts.pronunciations}")

    chapters, spoken_words = synthesize_chapters(
        book, engine, opts.voice, work / "wav", rules, log,
        jobs=opts.chapter_jobs, engine_factory=engine_factory, progress=progress,
        speak_titles=opts.speak_titles, title_pause=opts.title_pause,
    )
    if progress is not None:
        progress({"phase": "packaging"})
    if opts.normalize and chapters:
        normalized = loudness.normalize_book([c.wav for c in chapters], work, log)
        chapters = [ChapterAudio(title=c.title, wav=w) for c, w in zip(chapters, normalized)]
    page_timings = [align_words(c.text.split(), words) for c, words in zip(book.chapters, spoken_words)]

    chapter_dir = out / "chapters"
    mp3s: list[ChapterAudio] = []
    mp3_names: list[str] = []
    for number, (chapter, audio) in enumerate(zip(book.chapters, chapters), start=1):
        # Always re-encode so an MP3 can never be older than the chapter audio it came from.
        mp3 = chapter_dir / f"{number:02d} - {_safe_title(chapter.title)}.mp3"
        wav_to_mp3(audio.wav, mp3, chapter.title, book.author, number,
                   album=book.title, narrator=book.narrator, year=book.year,
                   genre=book.genre, description=book.description, cover=mp3_cover, quality=opts.quality)
        mp3s.append(ChapterAudio(title=chapter.title, wav=audio.wav))
        mp3_names.append(mp3.name)
    log(f"Per-chapter MP3s in {chapter_dir}")

    m4b = out / f"{_safe_title(book.title)}.m4b"
    log("Packaging chaptered .m4b...")
    build_m4b(mp3s, m4b, work, book.title, book.author,
              gap_seconds=opts.chapter_pause, narrator=book.narrator, year=book.year,
              genre=book.genre, description=book.description, cover=cover_path, quality=opts.quality)
    write_book_manifest(out, book, name, m4b.name, mp3_names, page_timings, voice=opts.voice)
    log(f"Done: {m4b}")
    return m4b


def write_book_manifest(out: Path, book: Book, stem: str, m4b_name: str, mp3_names: list[str],
                        timings: list[list[tuple[float, float]]] | None = None,
                        voice: str | None = None) -> Path:
    """Save title, author, voice, chapter text and word timings next to the audio, for the web app."""
    manifest = {
        "stem": stem,
        "title": book.title,
        "author": book.author,
        "voice": voice,  # the Kokoro voice that read the book; None for books made before this was saved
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
