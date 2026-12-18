"""Claude cleanup for PDF and TXT input (and transcription of scanned PDFs).

Chunks are cached in work/<book>/cleaned/, so a rerun after a crash does not pay twice.
"""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .chapters import word_count
from .chunking import chunk_units, estimate_tokens
from .extract_pdf import render_pages_png

MODEL = "claude-haiku-5-5"
MAX_OUTPUT_TOKENS = 64_000
# Haiku 5.5 list prices in USD per million tokens (prompts up to 100K tokens).
# Check https://www.anthropic.com/pricing if these change.
PRICE_INPUT_PER_MTOK = 0.10
PRICE_OUTPUT_PER_MTOK = 0.50
BATCH_DISCOUNT = 0.5
WORD_CHANGE_THRESHOLD = 0.03  # flag chunks whose word count moves more than 3%
SCANNED_PAGES_PER_REQUEST = 8
IMAGE_TOKENS_PER_PAGE = 2000  # rough estimate for a 150 dpi page image
PAGE_OUTPUT_TOKENS = 800      # rough estimate for the text of one page

SYSTEM_PROMPT = """You are cleaning up text extracted from a book so that it can be read aloud by a text-to-speech system. The author's words must be preserved exactly.

Do the following:
1. Remove page numbers, running headers and footers (such as a book or chapter title repeated at the top or bottom of pages), and footnote reference markers (for example superscript numbers or [12] attached to words).
2. Rejoin words that were hyphenated across a line break (for example "exam-" followed by "ple" becomes "example"). Keep hyphens that belong to the word, such as "well-known".
3. Fix broken ligatures and character-encoding artifacts (for example a ligature character that should be "fi" or "fl", or stray characters left by PDF extraction).
4. If the text has two columns, output the left column first, then the right column, so the text reads in order.
5. Put a line containing exactly <<<CHAPTER: Title>>> before the first line of each chapter, using the chapter's title exactly as printed, including any part heading (for example <<<CHAPTER: Part Two: The Storm>>>). Use this marker only for real chapter, part, prologue, epilogue, introduction, or similar section starts, never for ordinary headings inside a chapter. If a chapter has no printed title you can find, write the marker with nothing after the colon: <<<CHAPTER:>>>.
6. Keep paragraph breaks. Join lines that were broken only by page or column layout.
7. If the text includes a title page showing the book's title and author, put one line <<<BOOK: Title | Author>>> as the very first line. If there is no title page, leave this line out.

Never paraphrase, summarize, shorten, translate, or "correct" the author's wording, spelling, punctuation, grammar, or style. Do not add any words, notes, explanations, or commentary of your own. If you are unsure whether something is a page artifact, leave it in.

If the input is page images instead of text, transcribe the printed text of each page in order, then apply the same rules. Output only the cleaned text and nothing else."""


class CleanupError(RuntimeError):
    """Something went wrong in the Claude step; the message is shown to the user."""


class CleanupAborted(RuntimeError):
    """The user declined the cost estimate."""


@dataclass
class Job:
    index: int
    key: str                       # cache file name
    raw_text: str | None           # text jobs: the input chunk (for the word-count check)
    build_content: Callable[[], Any]  # returns the user message content
    input_tokens: int
    output_tokens: int


@dataclass
class CostEstimate:
    jobs: int
    input_tokens: int
    output_tokens: int
    usd: float


def _cache_key(index: int, payload: str) -> str:
    digest = hashlib.sha256(f"{MODEL}\n{SYSTEM_PROMPT}\n{payload}".encode("utf-8")).hexdigest()
    return f"{index:04d}_{digest[:12]}.txt"


def _client():
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise CleanupError(
            "No ANTHROPIC_API_KEY found. Copy .env.example to .env and put your key on the "
            "ANTHROPIC_API_KEY line, or run again with --no-claude."
        )
    import anthropic  # imported here so --no-claude runs without the SDK being used

    return anthropic.Anthropic(api_key=api_key)


def estimate_cost(jobs: list[Job], batch: bool) -> CostEstimate:
    input_tokens = sum(j.input_tokens for j in jobs) + estimate_tokens(SYSTEM_PROMPT) * len(jobs)
    output_tokens = sum(j.output_tokens for j in jobs)
    usd = (input_tokens * PRICE_INPUT_PER_MTOK + output_tokens * PRICE_OUTPUT_PER_MTOK) / 1_000_000
    if batch:
        usd *= BATCH_DISCOUNT
    return CostEstimate(len(jobs), input_tokens, output_tokens, usd)


def _text_jobs(units: list[str], work_dir: Path) -> list[Job]:
    jobs: list[Job] = []
    for i, chunk in enumerate(chunk_units(units), start=1):
        content = f"Clean up this text according to your instructions:\n\n{chunk}"
        jobs.append(
            Job(
                index=i,
                key=_cache_key(i, chunk),
                raw_text=chunk,
                build_content=lambda c=content: c,
                input_tokens=estimate_tokens(chunk),
                output_tokens=estimate_tokens(chunk),
            )
        )
    return jobs


def _scanned_jobs(pdf: Path, page_count: int) -> list[Job]:
    jobs: list[Job] = []
    groups = [
        list(range(start, min(start + SCANNED_PAGES_PER_REQUEST, page_count)))
        for start in range(0, page_count, SCANNED_PAGES_PER_REQUEST)
    ]
    for i, pages in enumerate(groups, start=1):
        def build(pages=pages) -> list[dict]:
            content: list[dict] = []
            for png in render_pages_png(pdf, pages):
                content.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(png).decode("ascii"),
                        },
                    }
                )
            content.append(
                {"type": "text", "text": f"Transcribe and clean these {len(pages)} page images, in order."}
            )
            return content

        payload = f"{pdf.name}|{pdf.stat().st_size}|{pages[0]}-{pages[-1]}"
        jobs.append(
            Job(
                index=i,
                key=_cache_key(i, payload),
                raw_text=None,
                build_content=build,
                input_tokens=len(pages) * IMAGE_TOKENS_PER_PAGE,
                output_tokens=len(pages) * PAGE_OUTPUT_TOKENS,
            )
        )
    return jobs


def _call_once(client, content) -> str:
    with client.messages.stream(
        model=MODEL,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": content}],
    ) as stream:
        message = stream.get_final_message()
    if message.stop_reason == "refusal":
        raise CleanupError("Claude declined to process a chunk (stop_reason=refusal).")
    if message.stop_reason == "max_tokens":
        raise CleanupError("A chunk's output was cut off (max_tokens). Try again with a smaller chunk.")
    return "".join(block.text for block in message.content if block.type == "text")


def _run_batch(client, pending: list[Job], log: Callable[[str], None]) -> dict[str, str]:
    """Message Batches API: half price, results within about 24 hours, usually much sooner."""
    import time

    requests = [
        {
            "custom_id": job.key,
            "params": {
                "model": MODEL,
                "max_tokens": MAX_OUTPUT_TOKENS,
                "system": SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": job.build_content()}],
            },
        }
        for job in pending
    ]
    batch = client.messages.batches.create(requests=requests)
    log(f"Submitted batch {batch.id} with {len(requests)} chunks. Waiting for results...")
    while True:
        batch = client.messages.batches.retrieve(batch.id)
        if batch.processing_status == "ended":
            break
        counts = batch.request_counts
        log(f"  batch status: processing (done {counts.succeeded + counts.errored}, waiting {counts.processing})")
        time.sleep(30)

    texts: dict[str, str] = {}
    failures: list[str] = []
    for result in client.messages.batches.results(batch.id):
        if result.result.type == "succeeded":
            message = result.result.message
            if message.stop_reason == "refusal":
                failures.append(f"{result.custom_id} (refused)")
                continue
            texts[result.custom_id] = "".join(b.text for b in message.content if b.type == "text")
        else:
            failures.append(f"{result.custom_id} ({result.result.type})")
    if failures:
        raise CleanupError(
            "Some chunks failed in the batch: " + ", ".join(failures)
            + ". Run the same command again; finished chunks are cached and will not be re-billed."
        )
    return texts


def _run(jobs: list[Job], work_dir: Path, *, batch: bool, ask: Callable[[str], bool],
         log: Callable[[str], None]) -> list[str]:
    cache_dir = work_dir / "cleaned"
    cache_dir.mkdir(parents=True, exist_ok=True)

    results: dict[str, str] = {}
    pending: list[Job] = []
    for job in jobs:
        cached = cache_dir / job.key
        if cached.exists():
            results[job.key] = cached.read_text(encoding="utf-8")
        else:
            pending.append(job)
    log(f"{len(jobs)} chunk(s) total, {len(jobs) - len(pending)} already cached, {len(pending)} to send to Claude.")

    if pending:
        est = estimate_cost(pending, batch)
        log(
            f"Estimated input ~{est.input_tokens:,} tokens, output ~{est.output_tokens:,} tokens, "
            f"cost ~${est.usd:.2f} with {MODEL}"
            + (" (batch: 50% off)" if batch else "")
            + ". Estimates only; actual usage depends on the text."
        )
        if not ask("Send these chunks to Claude and continue?"):
            raise CleanupAborted("Cancelled before any API call was made.")
        client = _client()
        if batch:
            fresh = _run_batch(client, pending, log)
            for job in pending:
                results[job.key] = fresh[job.key]
                (cache_dir / job.key).write_text(fresh[job.key], encoding="utf-8")
        else:
            for n, job in enumerate(pending, start=1):
                log(f"  cleaning chunk {job.index} ({n}/{len(pending)})...")
                text = _call_once(client, job.build_content())
                results[job.key] = text
                (cache_dir / job.key).write_text(text, encoding="utf-8")
    return [results[job.key] for job in jobs]


def review_notes(jobs: list[Job], outputs: list[str]) -> list[str]:
    """Word-count safeguard for text input: flag chunks that changed by more than ~3%."""
    notes: list[str] = []
    for job, cleaned in zip(jobs, outputs):
        if job.raw_text is None:
            continue  # scanned pages have no text baseline to compare with
        before = word_count(job.raw_text)
        after = word_count(cleaned)
        if before == 0:
            continue
        change = abs(after - before) / before
        if change > WORD_CHANGE_THRESHOLD:
            notes.append(
                f"Chunk {job.index}: word count changed by {change:.1%} ({before} -> {after}). "
                "Compare this section with the original book before trusting the audio."
            )
    return notes


def clean_text(units: list[str], work_dir: Path, *, batch: bool, ask: Callable[[str], bool],
               log: Callable[[str], None]) -> tuple[str, list[str]]:
    """Clean text units (PDF pages or TXT paragraphs). Returns (cleaned text, review notes)."""
    jobs = _text_jobs(units, work_dir)
    outputs = _run(jobs, work_dir, batch=batch, ask=ask, log=log)
    return "\n\n".join(outputs), review_notes(jobs, outputs)


def clean_scanned_pdf(pdf: Path, page_count: int, work_dir: Path, *, batch: bool,
                      ask: Callable[[str], bool], log: Callable[[str], None]) -> tuple[str, list[str]]:
    """Transcribe an image-only PDF with Claude vision. Returns (text, review notes)."""
    jobs = _scanned_jobs(pdf, page_count)
    outputs = _run(jobs, work_dir, batch=batch, ask=ask, log=log)
    return "\n\n".join(outputs), []
