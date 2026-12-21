"""Start the web app: `book2audio-web` (localhost) or `book2audio-web --host 0.0.0.0` (phone on Wi-Fi)."""

from __future__ import annotations

import os
import socket
from functools import partial
from pathlib import Path

import typer
import uvicorn
from dotenv import load_dotenv

from ..package import DEFAULT_QUALITY, MissingFFmpeg, check_ffmpeg, get_quality
from ..pipeline import RunOptions
from ..quotes import QuoteStore
from ..tts import DEFAULT_VOICE, get_engine
from .app import create_app
from .jobs import JobManager

app = typer.Typer(
    add_completion=False,
    help="Run the book2audio web app. Upload a book, approve the cost, then listen.",
)

LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def lan_ip() -> str:
    """The address other devices on your Wi-Fi use to reach this laptop. Sends no traffic."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host",
                             help="127.0.0.1 = this computer only. 0.0.0.0 = phones and other devices on your Wi-Fi (needs WEB_PASSWORD)."),
    port: int = typer.Option(8000, "--port", help="Port to listen on."),
    voice: str = typer.Option(DEFAULT_VOICE, "--voice", help="Default Kokoro voice."),
    quality: str = typer.Option(DEFAULT_QUALITY, "--quality",
                                help="Size of the final files: high (largest), standard or small."),
    pronunciations: Path = typer.Option(Path("pronunciations.txt"), "--pronunciations"),
    work_dir: Path = typer.Option(Path("work"), "--work-dir"),
    output_dir: Path = typer.Option(Path("output"), "--output-dir"),
    upload_dir: Path = typer.Option(Path("uploads"), "--upload-dir"),
) -> None:
    load_dotenv()  # reads .env: ANTHROPIC_API_KEY and WEB_PASSWORD
    password = os.environ.get("WEB_PASSWORD", "").strip() or None
    if host not in LOCAL_HOSTS and not password:
        typer.secho(
            "Add WEB_PASSWORD=some-long-password to .env before serving on the network. "
            "Anyone on your Wi-Fi could otherwise upload books and use your Claude key.",
            fg=typer.colors.RED, err=True,
        )
        raise typer.Exit(code=1)
    try:
        check_ffmpeg()
    except MissingFFmpeg as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    try:
        get_quality(quality)
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    opts = RunOptions(
        voice=voice,
        quality=quality,
        pronunciations=pronunciations,
        work_root=work_dir,
        output_root=output_dir,
    )
    manager = JobManager(partial(get_engine, "kokoro"), upload_dir, opts)
    application = create_app(manager, output_dir, password, QuoteStore(Path("quotes.json")))

    typer.echo("")
    typer.echo("book2audio web app is starting.")
    typer.echo(f"  On this computer: http://127.0.0.1:{port}")
    if host not in LOCAL_HOSTS:
        typer.echo(f"  From your phone (same Wi-Fi): http://{lan_ip()}:{port}")
        typer.echo("  Log in with any username and the WEB_PASSWORD from .env.")
    typer.echo("Press Ctrl+C to stop.")
    uvicorn.run(application, host=host, port=port, log_level="warning")
