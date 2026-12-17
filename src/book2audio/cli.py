from __future__ import annotations

from functools import partial
from pathlib import Path

import typer
from dotenv import load_dotenv

from . import __version__
from .cleanup_claude import CleanupAborted, CleanupError
from .package import MissingFFmpeg
from .pipeline import RunOptions, build_audiobook
from .tts import DEFAULT_VOICE, get_engine

app = typer.Typer(
    add_completion=False,
    help="Turn an EPUB, PDF or TXT book into an audiobook with a free local voice.",
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"book2audio {__version__}")
        raise typer.Exit()


@app.command()
def main(
    input_file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True,
                                      help="Path to the book (.epub, .pdf or .txt)."),
    voice: str = typer.Option(DEFAULT_VOICE, "--voice", help="Kokoro voice name, e.g. af_heart, bm_george."),
    no_claude: bool = typer.Option(True, "--no-claude/--with-claude",
                                   help="Default: skip Claude and use basic regex cleanup (no API calls). "
                                        "Pass --with-claude for Claude cleanup."),
    batch: bool = typer.Option(False, "--batch", help="Use the Message Batches API for cleanup (half price, slower)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask to confirm the Claude cost estimate."),
    pronunciations: Path = typer.Option(Path("pronunciations.txt"), "--pronunciations",
                                        help="Word = spoken form file for names and odd terms."),
    work_dir: Path = typer.Option(Path("work"), "--work-dir", help="Cache and intermediate files."),
    output_dir: Path = typer.Option(Path("output"), "--output-dir", help="Final audio files."),
    chapter_jobs: int = typer.Option(2, "--chapter-jobs", min=1,
                                     help="Chapters to voice at the same time. Each gets an equal share of the CPU cores."),
    version: bool = typer.Option(False, "--version", callback=_version_callback, is_eager=True,
                                 help="Show the version and exit."),
) -> None:
    """Convert INPUT_FILE into an .m4b audiobook (plus per-chapter MP3s)."""
    load_dotenv()  # reads .env from the current folder, if present

    def log(message: str) -> None:
        typer.echo(message)

    def ask(question: str) -> bool:
        if yes:
            return True
        return typer.confirm(question, default=False)

    opts = RunOptions(
        voice=voice,
        no_claude=no_claude,
        batch=batch,
        pronunciations=pronunciations,
        work_root=work_dir,
        output_root=output_dir,
        chapter_jobs=chapter_jobs,
    )
    try:
        engine_factory = partial(get_engine, "kokoro")  # picklable, so worker processes can build their own
        build_audiobook(input_file, engine_factory(), opts, ask, log, engine_factory=engine_factory)
    except MissingFFmpeg as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    except (CleanupError, CleanupAborted, ValueError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
