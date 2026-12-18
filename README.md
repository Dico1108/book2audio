# book2audio

Turn an EPUB, PDF or TXT book into an audiobook, using a free text-to-speech voice that runs on your own computer ([Kokoro](https://github.com/hexgrad/kokoro)).

- **EPUB**: read directly, chapters follow the book's table of contents. No API calls.
- **Text PDF / TXT**: text is cleaned with Claude (`claude-haiku-5-5`) to remove page numbers, running headers, footnote markers, hyphenation breaks and ligature errors. Claude never rewrites the author's words, and any chunk whose word count changes by more than 3% is flagged in `review.txt`.
- **Scanned PDF**: pages are sent as images to Claude, which transcribes and cleans them.
- **Output**: one `.m4b` audiobook with chapter markers and title/author tags, plus one MP3 per chapter.

Use it only for books you own, for personal use.

## Setup

You need Python 3.11+, `uv`, and `ffmpeg`. First, check what you already have. Open a terminal in the `book2audio` folder and run the commands for your system below.

### Windows (PowerShell)

```powershell
winget install --id astral-sh.uv -e
winget install --id Gyan.FFmpeg -e
```

Close and reopen the terminal so the new commands are on your PATH. Then:

```powershell
cd path\to\book2audio
uv sync --extra dev
copy .env.example .env
notepad .env
```

Put your key on the `ANTHROPIC_API_KEY=` line in `.env` and save.

### macOS (Terminal)

```bash
brew install uv ffmpeg
cd path/to/book2audio
uv sync --extra dev
cp .env.example .env
open -e .env
```

Without Homebrew, install uv with `curl -LsSf https://astral.sh/uv/install.sh | sh` and get ffmpeg from [ffmpeg.org](https://ffmpeg.org/download.html).

### Linux (Ubuntu/Debian example)

```bash
sudo apt install ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh
cd path/to/book2audio
uv sync --extra dev
cp .env.example .env
nano .env
```

On Fedora use `sudo dnf install ffmpeg`. On Arch use `sudo pacman -S ffmpeg`.

`uv sync` creates a local `.venv` and installs everything from `pyproject.toml`. If it does not find Python 3.11+, uv downloads one for you. The Kokoro package pulls in PyTorch, which is a large download (about 1 GB or more), so the first sync takes a while.

On the first real run, Kokoro also downloads its voice model (around 300 MB) from Hugging Face. This happens once and is cached.

### Anthropic API key and a spend limit

Only EPUB files and `--no-claude` runs work without a key. For PDF/TXT cleanup and scanned PDFs you need one:

1. Sign in at [console.anthropic.com](https://console.anthropic.com). The Console is separate from the claude.ai chat subscription.
2. Create an API key under **API Keys**. Copy it once. You can't view it again.
3. Set a monthly spend limit: in the Console, open the spend or billing limits settings and set a monthly cap. Do this before your first real run.
4. Put the key in `.env` as `ANTHROPIC_API_KEY=...`. The `.env` file is git-ignored and never leaves your computer.

## Usage

```text
book2audio path/to/book.(epub|pdf|txt) [--voice NAME] [--no-claude] [--batch] [--yes]
```

Examples:

```bash
# EPUB: no API calls at all
uv run book2audio input/my-book.epub

# Text PDF: Claude cleans it up. You are shown an estimate and asked to confirm
uv run book2audio input/my-essay.pdf

# Same, but skip the confirmation prompt
uv run book2audio input/my-essay.pdf --yes

# Use a British voice
uv run book2audio input/my-book.epub --voice bm_george

# Half-price cleanup via the Message Batches API (slower, may take hours)
uv run book2audio input/my-book.pdf --batch

# No Claude at all: basic regex cleanup, works offline
uv run book2audio input/my-book.txt --no-claude
```

On Windows PowerShell, the same commands work as written.

Output goes to `output/<book name>/`:

```text
output/my-book/
  my-book.m4b        <- the audiobook
  cover.jpg          <- the cover picture (also embedded in the .m4b and MP3s)
  chapters/          <- one MP3 per chapter
  review.txt         <- chunks Claude changed a lot (check these)
work/my-book/         <- cache and intermediate files (safe to delete when finished)
  chapters.json      <- the chapters found, saved before any audio is made
```

### Chapter titles, pauses and book details

- `--speak-titles` (default) reads each chapter title aloud, then a pause of `--title-pause` seconds (default 1.0). `--no-speak-titles` skips the titles.
- `--chapter-pause SECONDS` (default 2.0) is the silence between chapters in the `.m4b`.
- The chapter list is printed before voicing starts, so check the splits there. The same list is in `work/<book>/chapters.json`.
- Book details come from the file, then from an optional `book.yaml` next to the input, then from flags (flags win). Fields: `title`, `author`, `narrator`, `year`, `genre`, `description`. The narrator defaults to `Kokoro – <voice>`.

```yaml
# book.yaml, next to the input file
title: The Long Road
author: Ada Tester
year: 1932
genre: Fiction
description: A short description of the book.
```

```bash
uv run book2audio input/my-book.epub --author "Ada Tester" --cover art/my-cover.png --chapter-pause 3
```

Cover art is looked for in this order: `--cover FILE`, `cover.jpg` or `cover.png` next to the input, the cover the EPUB declares, the first page of a PDF, and finally a plain generated cover with the title and author.

### Pronunciations

Create a `pronunciations.txt` in the project folder, one entry per line:

```text
# word = how it should be spoken
Hermione = Her-my-oh-nee
Nyx = nicks
```

Matching is whole-word and case-insensitive.

### Resuming and reruns

- Claude-cleaned chunks are cached in `work/`. If a run crashes, rerunning the same command does not pay for those chunks again.
- Finished chapter WAVs are kept in `work/`. A rerun skips them and only generates the missing chapters.
- To regenerate a book from scratch, delete its `work/<book name>` folder.

## Web app (upload and listen from your phone)

The web app runs on your laptop. Upload a book in the browser, approve the Claude cost, then listen or download, from your laptop or your phone.

1. Add a password to `.env` (use a long one; it is only for your home network):

   ```text
   WEB_PASSWORD=pick-a-long-password
   ```

2. Start the server:

   ```powershell
   $env:UV_PROJECT_ENVIRONMENT = "C:\Users\contr\.venvs\book2audio"
   uv run book2audio-web --host 0.0.0.0 --port 8000
   ```

   It prints two addresses. On the laptop, open `http://127.0.0.1:8000`. On your phone (same Wi-Fi), open the `http://<laptop-ip>:8000` address it prints.

3. The first time, Windows Firewall will ask whether to allow Python to accept connections. Allow it on **Private** networks. Without that, your phone can't connect.

4. Log in with any username and the `WEB_PASSWORD`.

Use `--host 127.0.0.1` to keep it on the laptop only; no password is needed then. The server refuses to start on the network without `WEB_PASSWORD`.

How a job works: upload a PDF, EPUB or TXT. The job waits in the queue, then runs one book at a time. A PDF or TXT that goes to Claude pauses and shows the cost estimate; press **Approve and continue** or **Cancel**. Tick **Skip Claude cleanup** for a free, basic run. When it's done, the page shows the chapters to play and a download link for the `.m4b`.

Notes:
- Jobs are kept in memory. Finished audiobooks stay in `output/` and show up in the Library after a restart, but a job still running when you stop the server is lost.
- Uploads are stored in `uploads/` (git-ignored).
- Traffic is plain HTTP on your home network. Keep the password private and don't open the port to the internet.

## Rough costs

These are estimates. They depend on the book and on current prices, which the tool confirms before any paid call.

- **Text PDF or TXT (Claude cleanup):** Haiku 5.5 is $0.10 per million input tokens and $0.50 per million output tokens. A 300-page text book is roughly 250,000 tokens, so expect about **$0.10–0.20**. `--batch` halves that.
- **Scanned PDF:** images cost more input tokens per page, so expect about **$0.20–0.40** for a 300-page scan.
- **EPUB, `--no-claude`, and all voice generation:** free. Kokoro runs locally, but it is CPU-heavy. A long book can take a while without a GPU.

The estimate printed before each run is the real number to go by.

## Development

```bash
uv run pytest
```

The tests generate their own sample EPUB and PDFs and use a fake voice engine, so they need no API key and no model download. Tests that build audio need ffmpeg and are skipped without it.

## Project layout

```text
src/book2audio/
  cli.py              command-line entry point (typer)
  pipeline.py         the steps, in order
  detect.py           EPUB / text PDF / scanned PDF / TXT detection
  extract_epub.py     EPUB chapters via the table of contents
  extract_pdf.py      PDF text, metadata and page images
  cleanup_claude.py   Claude cleanup, cache, batch mode, cost estimate, word-count check
  cleanup_basic.py    regex cleanup for --no-claude
  chunking.py         sentence-safe chunking for Claude
  chapters.py         chapter markers and word counts
  tts.py              TTS interface and Kokoro engine (Piper can be added here)
  pronunciations.py   pronunciations.txt handling
  package.py          ffmpeg: MP3s and the chaptered .m4b
tests/                pytest suite
```

## Troubleshooting

- **`ffmpeg was not found`**: install it (see Setup) and open a new terminal.
- **`No ANTHROPIC_API_KEY found`**: check that `.env` is in the project folder and the key is on the `ANTHROPIC_API_KEY=` line. Or run with `--no-claude`.
- **A chunk is flagged in `review.txt`**: open the matching section of the original book and compare it with `work/<book>/cleaned.txt`.
