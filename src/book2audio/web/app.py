"""HTTP routes for the local web app."""

from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .jobs import JobManager

STATIC = Path(__file__).parent / "static"


def _relative(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def create_app(manager: JobManager, output_root: Path, password: str | None) -> FastAPI:
    basic = HTTPBasic(auto_error=False)

    def require_password(creds: HTTPBasicCredentials | None = Depends(basic)) -> None:
        if password is None:
            return  # localhost-only mode: no password needed
        if creds is None or not secrets.compare_digest(creds.password, password):
            raise HTTPException(
                status_code=401,
                detail="Password required",
                headers={"WWW-Authenticate": 'Basic realm="book2audio"'},
            )

    app = FastAPI(title="book2audio", dependencies=[Depends(require_password)])

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.post("/api/jobs")
    async def upload(file: UploadFile = File(...), no_claude: bool = False) -> dict:
        data = await file.read()
        try:
            job = manager.submit(file.filename or "book", data, no_claude=no_claude)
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
            if not m4bs:
                continue
            chapter_dir = folder / "chapters"
            chapters = sorted(chapter_dir.glob("*.mp3")) if chapter_dir.exists() else []
            items.append({
                "name": folder.name,
                "m4b": _relative(m4bs[0], output_root),
                "chapters": [_relative(c, output_root) for c in chapters],
            })
        return items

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
