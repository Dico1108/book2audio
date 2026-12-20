"""HTTP routes for the local web app."""

from __future__ import annotations

import json
import secrets
import shutil
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .. import book_details
from ..progress import ProgressStore
from ..quotes import SORTS, QuoteStore
from ..voices import VOICES, resolve_voice, sample_path, sample_url
from .jobs import JobManager

STATIC = Path(__file__).parent / "static"


class QuoteIn(BaseModel):
    book_stem: str
    chapter_number: int
    text: str
    position_seconds: float | None = None
    tags: list[str] = Field(default_factory=list)
    word_start: int | None = Field(default=None, ge=0)  # index into the chapter's words
    word_end: int | None = Field(default=None, ge=0)    # inclusive


class TagsIn(BaseModel):
    tags: list[str] = Field(default_factory=list)


class DetailsIn(BaseModel):
    title: str | None = None
    author: str | None = None
    voice_label: str | None = None
    color: str | None = None


class ProgressIn(BaseModel):
    index: int = Field(ge=0)
    time: float = Field(ge=0)
    duration: float = Field(ge=0, default=0)


def _plain_path(path: Path) -> Path:
    """Resolve a path without Windows' \\\\?\\ long-path prefix, so paths compare equal."""
    text = str(path.resolve())
    if text.startswith("\\\\?\\"):
        text = text[4:]
    return Path(text)


def _relative(path: Path, root: Path) -> str:
    return _plain_path(path).relative_to(_plain_path(root)).as_posix()


def create_app(manager: JobManager, output_root: Path, password: str | None,
               quotes: QuoteStore | None = None) -> FastAPI:
    basic = HTTPBasic(auto_error=False)
    quote_store = quotes or QuoteStore(output_root.parent / "quotes.json")
    progress_store = ProgressStore(output_root.parent / "progress.json")

    def require_password(creds: HTTPBasicCredentials | None = Depends(basic)) -> None:
        if password is None:
            return  # localhost-only mode: no password needed
        if creds is None or not secrets.compare_digest(creds.password, password):
            raise HTTPException(
                status_code=401,
                detail="Password required",
                headers={"WWW-Authenticate": 'Basic realm="book2audio"'},
            )

    def load_manifest(stem: str) -> dict:
        """book.json for one book. Refuses any stem that points outside the output folder."""
        root = output_root.resolve()
        path = (root / stem / "book.json").resolve()
        if root not in path.parents or not path.is_file():
            raise HTTPException(
                status_code=404,
                detail="The text is not saved for this book. Books made before the text feature need to be made again.",
            )
        return json.loads(path.read_text(encoding="utf-8"))

    app = FastAPI(title="book2audio", dependencies=[Depends(require_password)])

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/voices")
    def voices() -> list[dict]:
        return [
            {
                "name": v.name,
                "label": v.label,
                "accent": v.accent,
                "gender": v.gender,
                "blend": v.blend,
                "sample": sample_url(v.name) if sample_path(output_root, v.name).is_file() else None,
            }
            for v in VOICES
        ]

    @app.post("/api/jobs")
    async def upload(file: UploadFile = File(...), no_claude: bool = True,
                     voice: str | None = None, normalize: bool = True, credits: bool = True) -> dict:
        data = await file.read()
        try:
            job = manager.submit(file.filename or "book", data, no_claude=no_claude, voice=voice,
                                 normalize=normalize, credits=credits)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return job.to_dict()

    @app.get("/api/jobs")
    def list_jobs() -> list[dict]:
        return [job.to_dict() for job in manager.list()]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="No such job")
        return job.to_dict()

    @app.post("/api/jobs/{job_id}/approve")
    def approve(job_id: str, yes: bool = True) -> dict:
        try:
            job = manager.approve(job_id, yes)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="No such job") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return job.to_dict()

    @app.get("/api/library")
    def library() -> list[dict]:
        items: list[dict] = []
        if not output_root.exists():
            return items
        for folder in sorted(p for p in output_root.iterdir() if p.is_dir()):
            m4bs = sorted(folder.glob("*.m4b"))
            # A book stays in the library after its .m4b is deleted, as long as its book.json is there.
            if not m4bs and not (folder / "book.json").is_file():
                continue
            chapter_dir = folder / "chapters"
            chapters = sorted(chapter_dir.glob("*.mp3")) if chapter_dir.exists() else []
            # When the audiobook was finished: used for "date added" sorting.
            dated = m4bs[0] if m4bs else folder / "book.json"
            # The chapter count from book.json, so a book with its MP3s removed keeps its progress.
            count = len(chapters)
            if (folder / "book.json").is_file():
                try:
                    count = len(json.loads((folder / "book.json").read_text(encoding="utf-8")).get("chapters", [])) or count
                except (OSError, ValueError):
                    pass
            items.append({
                "name": folder.name,
                "m4b": _relative(m4bs[0], output_root) if m4bs else None,
                "chapters": [_relative(c, output_root) for c in chapters],
                "chapter_count": count,
                "added": int(dated.stat().st_mtime),
            })
        return items

    @app.post("/api/books/{stem}/convert")
    def convert_book(stem: str) -> dict:
        """Make the audiobook again from the PDF kept in the book's folder, with the book's own voice."""
        manifest = load_manifest(stem)
        folder = output_root.resolve() / stem
        pdfs = sorted(folder.glob("*.pdf"))
        if not pdfs:
            raise HTTPException(status_code=404, detail="No PDF is kept for this book.")
        try:
            job = manager.submit(pdfs[0].name, pdfs[0].read_bytes(), no_claude=True,
                                 voice=manifest.get("voice") or None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return job.to_dict()

    @app.get("/api/books/{stem}")
    def book_summary(stem: str) -> dict:
        """Title, author and chapter list (no text). The text comes from /api/books/{stem}/chapters/{n}."""
        manifest = load_manifest(stem)
        edits = book_details.load(output_root.resolve() / stem)
        voice = resolve_voice(manifest.get("voice") or "")
        return {
            "stem": stem,
            "title": edits.get("title", manifest["title"]),
            "author": edits.get("author", manifest["author"]),
            "color": edits.get("color"),
            "voice": None if voice is None else {
                "name": voice.name, "label": edits.get("voice_label", voice.label),
                "accent": voice.accent, "gender": voice.gender,
            },
            "m4b": f"{stem}/{manifest['m4b']}",
            "chapters": [
                {"number": c["number"], "title": c["title"], "mp3": f"{stem}/{c['mp3']}"}
                for c in manifest["chapters"]
            ],
        }

    @app.put("/api/books/{stem}/details")
    def edit_details(stem: str, body: DetailsIn) -> dict:
        """Change a book's title, author, voice label or cover colour. An empty value puts back the original."""
        load_manifest(stem)  # 404 unless this is a real book
        try:
            book_details.update(output_root.resolve() / stem, body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return book_summary(stem)

    @app.delete("/api/books/{stem}")
    def delete_book(stem: str) -> dict:
        """Delete one book's audio and text. Only a folder inside the output folder that has a book.json is removed."""
        root = output_root.resolve()
        folder = (root / stem).resolve()
        if folder.parent != root or not (folder / "book.json").is_file():
            raise HTTPException(status_code=404, detail="No book with that name.")
        shutil.rmtree(folder)
        progress_store.remove(stem)
        return {"deleted": stem}

    @app.get("/api/books/{stem}/chapters/{number}")
    def chapter_text(stem: str, number: int) -> dict:
        manifest = load_manifest(stem)
        for chapter in manifest["chapters"]:
            if chapter["number"] == number:
                words = chapter.get("words") or chapter["text"].split()
                return {
                    "stem": stem,
                    "book_title": manifest["title"],
                    "author": manifest["author"],
                    "number": number,
                    "title": chapter["title"],
                    "mp3": f"{stem}/{chapter['mp3']}",
                    "text": chapter["text"],
                    "words": words,
                    "timings": chapter.get("timings", []),  # empty for books made before read-along
                }
        raise HTTPException(status_code=404, detail="No such chapter")

    @app.get("/api/progress")
    def get_progress() -> dict:
        return progress_store.all()

    @app.put("/api/progress/{stem}")
    def put_progress(stem: str, body: ProgressIn) -> dict:
        manifest = load_manifest(stem)
        if body.index >= len(manifest["chapters"]):
            raise HTTPException(status_code=400, detail="No such chapter")
        try:
            return progress_store.set(stem, body.index, body.time, body.duration)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/quotes")
    def list_quotes(sort: str = "date") -> list[dict]:
        if sort not in SORTS:
            raise HTTPException(status_code=400, detail=f"Sort must be one of: {', '.join(SORTS)}")
        return quote_store.list(sort)

    @app.post("/api/quotes")
    def add_quote(body: QuoteIn) -> dict:
        manifest = load_manifest(body.book_stem)
        chapter = next((c for c in manifest["chapters"] if c["number"] == body.chapter_number), None)
        if chapter is None:
            raise HTTPException(status_code=404, detail="No such chapter")
        try:
            return quote_store.add(
                book_stem=body.book_stem,
                book_title=manifest["title"],
                author=manifest["author"],
                chapter_number=body.chapter_number,
                chapter_title=chapter["title"],
                text=body.text,
                position_seconds=body.position_seconds,
                tags=body.tags,
                word_start=body.word_start,
                word_end=body.word_end,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/quotes/{quote_id}/tags")
    def set_quote_tags(quote_id: str, body: TagsIn) -> dict:
        try:
            return quote_store.set_tags(quote_id, body.tags)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="No such quote") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/quotes/{quote_id}")
    def delete_quote(quote_id: str) -> dict:
        try:
            quote_store.delete(quote_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="No such quote") from exc
        return {"deleted": quote_id}

    @app.get("/files/{path:path}")
    def files(path: str, download: bool = False) -> FileResponse:
        root = output_root.resolve()
        target = (root / path).resolve()
        if root not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        media_type = "audio/mp4" if target.suffix.lower() == ".m4b" else None
        return FileResponse(
            target,
            media_type=media_type,
            filename=target.name if download else None,
        )

    return app
