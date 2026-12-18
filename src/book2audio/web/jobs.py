"""Background jobs: one book at a time, with a pause for cost approval before paid Claude calls."""

from __future__ import annotations

import queue
import re
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from ..cleanup_claude import CleanupAborted
from ..pipeline import RunOptions, _safe_name, build_audiobook
from ..voices import is_known_voice
from ..tts import TTSEngine

ALLOWED_SUFFIXES = {".pdf", ".epub", ".txt"}
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

QUEUED = "queued"
RUNNING = "running"
AWAITING_APPROVAL = "awaiting_approval"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

STALL_SECONDS = 600  # a running job with no output for this long is flagged on its card


@dataclass
class Job:
    id: str
    filename: str
    status: str = QUEUED
    question: str = ""
    lines: list[str] = field(default_factory=list)
    error: str = ""
    stem: str = ""          # output folder name under the output root
    m4b: str = ""           # path relative to the output root
    chapters: list[str] = field(default_factory=list)  # relative MP3 paths
    created: float = field(default_factory=time.time)
    progress: dict = field(default_factory=dict)  # latest event from the voicing step (see pipeline)
    updated: float = field(default_factory=time.time)  # last log line or progress event

    def to_dict(self) -> dict:
        idle = max(0, int(time.time() - self.updated))
        return {
            "id": self.id,
            "filename": self.filename,
            "status": self.status,
            "question": self.question,
            "log": self.lines[-40:],
            "error": self.error,
            "stem": self.stem,
            "m4b": self.m4b,
            "chapters": self.chapters,
            "progress": self.progress,
            "idle_seconds": idle,
            # Running with no log line or progress for a long time: probably stuck, worth a look.
            "stalled": self.status == RUNNING and idle > STALL_SECONDS,
        }


class JobManager:
    def __init__(self, engine_factory: Callable[[], TTSEngine], upload_root: Path,
                 opts: RunOptions, start_worker: bool = True) -> None:
        self._engine_factory = engine_factory
        self._engine: TTSEngine | None = None
        self._upload_root = upload_root
        self._opts = opts
        self._jobs: dict[str, Job] = {}
        self._events: dict[str, threading.Event] = {}
        self._approved: dict[str, bool] = {}
        self._input_path: dict[str, Path] = {}
        self._no_claude: dict[str, bool] = {}
        self._voice: dict[str, str] = {}
        self._options: dict[str, dict[str, bool]] = {}  # per job: normalize and credits
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        if start_worker:
            threading.Thread(target=self._worker, name="book2audio-worker", daemon=True).start()

    # ---- public API used by the web routes -------------------------------------------------

    def submit(self, original_name: str, data: bytes, no_claude: bool = True,
               voice: str | None = None, normalize: bool = True, credits: bool = True) -> Job:
        suffix = Path(original_name).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise ValueError("Only .pdf, .epub and .txt files are supported.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("File is larger than 200 MB.")
        voice = voice or self._opts.voice
        if not is_known_voice(voice):
            raise ValueError(f"Unknown voice '{voice}'.")
        job_id = uuid.uuid4().hex[:12]
        safe = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(original_name).name).strip(" ._") or "book"
        folder = self._upload_root / job_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / safe
        path.write_bytes(data)
        job = Job(id=job_id, filename=Path(original_name).name, stem=_safe_name(path.stem))
        mode = "basic cleanup, no Claude" if no_claude else "Claude cleanup"
        job.lines.append(f"Uploaded {job.filename} ({len(data) / 1_048_576:.1f} MB, {mode}, voice {voice}). Waiting in queue.")
        with self._lock:
            self._jobs[job_id] = job
            self._input_path[job_id] = path
            self._no_claude[job_id] = no_claude
            self._voice[job_id] = voice
            self._options[job_id] = {"normalize": normalize, "credits": credits}
        self._queue.put(job_id)
        return job

    def list(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created, reverse=True)

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def approve(self, job_id: str, yes: bool) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.status != AWAITING_APPROVAL:
                raise RuntimeError("This job is not waiting for approval.")
            self._approved[job_id] = yes
            self._events[job_id].set()
        return job

    # ---- worker ----------------------------------------------------------------------------

    def _worker(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                self._run(job_id)
            except Exception:  # never let the worker thread die
                job = self.get(job_id)
                if job is not None and job.status not in (DONE, CANCELLED):
                    job.status = FAILED
                    job.error = traceback.format_exc(limit=3)

    def _engine_once(self) -> TTSEngine:
        if self._engine is None:
            self._engine = self._engine_factory()
        return self._engine

    def _log(self, job: Job, message: str) -> None:
        with self._lock:
            job.lines.append(message)
            job.updated = time.time()

    def _progress(self, job: Job, event: dict) -> None:
        with self._lock:
            job.progress = event
            job.updated = time.time()

    def _ask(self, job: Job) -> Callable[[str], bool]:
        def ask(question: str) -> bool:
            event = threading.Event()
            with self._lock:
                self._events[job.id] = event
                self._approved[job.id] = False
                job.question = question
                job.status = AWAITING_APPROVAL
            event.wait()
            with self._lock:
                approved = self._approved.pop(job.id, False)
                self._events.pop(job.id, None)
                job.question = ""
                if approved:
                    job.status = RUNNING
            return approved
        return ask

    def _run(self, job_id: str) -> None:
        job = self.get(job_id)
        if job is None:
            return
        job.status = RUNNING
        path = self._input_path.pop(job_id)
        opts = replace(self._opts, no_claude=self._no_claude.pop(job_id, True),
                       voice=self._voice.pop(job_id, self._opts.voice),
                       **self._options.pop(job_id, {}))
        try:
            m4b = build_audiobook(
                path, self._engine_once(), opts,
                ask=self._ask(job),
                log=lambda message: self._log(job, message),
                engine_factory=self._engine_factory,
                progress=lambda event: self._progress(job, event),
            )
        except CleanupAborted:
            job.status = CANCELLED
            self._log(job, "Cancelled. No Claude call was made.")
            return
        except Exception as exc:  # shown to the user in the job card
            job.status = FAILED
            job.error = str(exc) or exc.__class__.__name__
            self._log(job, f"Failed: {job.error}")
            return

        out_dir = m4b.parent
        job.m4b = _relative(m4b, self._opts.output_root)
        job.chapters = [
            _relative(p, self._opts.output_root)
            for p in sorted((out_dir / "chapters").glob("*.mp3"))
        ]
        job.status = DONE
        self._log(job, "Ready to listen.")


def _plain_path(path: Path) -> Path:
    """Resolve a path without Windows' \\\\?\\ long-path prefix, so paths compare equal."""
    text = str(path.resolve())
    if text.startswith("\\\\?\\"):
        text = text[4:]
    return Path(text)


def _relative(path: Path, root: Path) -> str:
    return _plain_path(path).relative_to(_plain_path(root)).as_posix()
