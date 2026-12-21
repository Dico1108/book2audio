# book2audio

Turn an EPUB, PDF or TXT book into an audiobook, using a free text-to-speech voice that runs on your own computer ([Kokoro](https://github.com/hexgrad/kokoro)).

- **EPUB**: read directly, chapters follow the book's table of contents. No API calls.
- **Text PDF / TXT**: by default a free basic cleanup removes page numbers and footnote markers and rejoins hyphenated words. Add `--with-claude` and Claude (`claude-haiku-5-5`) cleans the text instead: it also removes running headers and footers and fixes two-column order. Claude never rewrites the author's words, and any chunk whose word count changes by more than 3% is flagged in `review.txt`.
- **Scanned PDF**: needs `--with-claude`. Pages are sent as images to Claude, which transcribes and cleans them.
- **Output**: one `.m4b` audiobook with chapter markers, tags and cover art, plus one MP3 per chapter. The whole book is evened out to one loudness level, and optional spoken opening and end credits are added.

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

Without `--with-claude`, nothing needs a key: EPUB files and PDF/TXT files with the basic cleanup. `--with-claude` and scanned PDFs need one:

1. Sign in at [console.anthropic.com](https://console.anthropic.com). The Console is separate from the claude.ai chat subscription.
2. Create an API key under **API Keys**. Copy it once. You can't view it again.
3. Set a monthly spend limit: in the Console, open the spend or billing limits settings and set a monthly cap. Do this before your first real run.
4. Put the key in `.env` as `ANTHROPIC_API_KEY=...`. The `.env` file is git-ignored and never leaves your computer.

## Usage

```text
book2audio path/to/book.(epub|pdf|txt) [--voice NAME] [--with-claude] [--batch] [--yes] [options]
```

Claude is off by default. Only `--with-claude` makes API calls.

Examples:

```bash
# EPUB, PDF or TXT with the free basic cleanup: no API calls
uv run book2audio input/my-book.epub

# Text PDF with Claude cleanup. You are shown an estimate and asked to confirm
uv run book2audio input/my-essay.pdf --with-claude

# Same, but skip the confirmation prompt
uv run book2audio input/my-essay.pdf --with-claude --yes

# Use a British voice
uv run book2audio input/my-book.epub --voice bm_george

# Half-price cleanup via the Message Batches API (slower, may take hours)
uv run book2audio input/my-book.pdf --with-claude --batch

# Scanned PDF: Claude transcribes the page images
uv run book2audio input/my-scan.pdf --with-claude
```

All options (`uv run book2audio --help` shows the same list):

| Option | Default | What it does |
|---|---|---|
| `--voice NAME` | `bf_emma` | Kokoro voice, e.g. `bm_lewis`, `bm_george` |
| `--with-claude` / `--no-claude` | off | Use Claude for PDF/TXT cleanup |
| `--batch` | off | Message Batches API for Claude cleanup (half price, slower) |
| `--yes`, `-y` | off | Skip the confirmation before paid Claude calls |
| `--pronunciations FILE` | `pronunciations.txt` | Spoken forms for names and odd words |
| `--speak-titles` / `--no-speak-titles` | on | Read each chapter title aloud |
| `--title-pause SECONDS` | 1.0 | Silence after a spoken title |
| `--chapter-pause SECONDS` | 2.0 | Silence between chapters |
| `--normalize` / `--no-normalize` | on | One loudness level for the whole book |
| `--quality NAME` | `standard` | Size of the final files: `high`, `standard` or `small` |
| `--credits` / `--no-credits` | on | Spoken opening and end credits |
| `--cover FILE` | see below | Cover picture |
| `--title`, `--author`, `--narrator`, `--year`, `--genre`, `--description` | from the book | Book details (override `book.yaml`) |
| `--chapter-jobs N` | 2 | Chapters voiced at the same time |
| `--work-dir`, `--output-dir` | `work`, `output` | Where cache and results go |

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

### Volume and spoken credits

- `--normalize` (default) measures the whole book once and applies one gain to every chapter, aiming at -19 LUFS with peaks under -3 dBTP. The gain is linear, so the voice's own dynamics are kept, and no chapter length or chapter marker moves. The MP3s get the same gain as the M4B. Turn it off with `--no-normalize`.
- `--credits` (default) adds two short chapters: **Opening Credits** ("Title, by Author. Narrated by Kokoro.") and **End Credits** ("This concludes Title, by Author."). A missing author is left out. They are normal chapters, so they appear in `chapters.json`, the M4B, the MP3s and the reader. Use `--no-credits` for none.

### File size

`--quality` sets how hard the final files are compressed. The voice is not generated again, so rerunning a finished book with another setting only repeats the packaging. Both `book2audio` and `book2audio-web` accept it.

| Setting | `.m4b` (AAC) | Chapter MP3s | Both, per hour of audio |
|---|---|---|---|
| `high` | 96 kbit/s | VBR 4 | about 56 MB |
| `standard` (default) | 64 kbit/s | VBR 6 | about 43 MB |
| `small` | 48 kbit/s | VBR 7 | about 34 MB |

The sizes were measured on a short speech recording in the voice's format (mono, 24 kHz), without covers, so a real book will differ somewhat. `high` is the setting used before this option existed. The MP3s carry a 600 px cover; `cover.jpg` and the `.m4b` keep the 1400 px one.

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
   $env:UV_PROJECT_ENVIRONMENT = "C:\Users\<you>\.venvs\book2audio"
   uv run book2audio-web --host 0.0.0.0 --port 8000
   ```

   The first line tells `uv` to use a virtual environment kept in a folder of your choice, outside the project, instead of creating `.venv` inside it. Use the folder where you installed the tools, or leave the line out to use the default `.venv` in the project.

   It prints two addresses. On the laptop, open `http://127.0.0.1:8000`. On your phone (same Wi-Fi), open the `http://<laptop-ip>:8000` address it prints.

3. The first time, Windows Firewall will ask whether to allow Python to accept connections. Allow it on **Private** networks. Without that, your phone can't connect.

4. Log in with any username and the `WEB_PASSWORD`.

Use `--host 127.0.0.1` to keep it on the laptop only; no password is needed then. The server refuses to start on the network without `WEB_PASSWORD`.

### Web app features

- **Library and resume:** finished books are listed with their cover. Your place in each book is saved, so you pick up where you stopped.
- **Read-along reader:** the text is highlighted word by word as the voice reads it. You can jump to any word.
- **Saved quotes:** select text in a book to save it as a quote, with tags.
- **Voice picker:** listen to a sample of each voice, and pick a blend of two voices of the same accent and gender.
- **Themes:** colour family, swatch and light or dark mode, chosen in the page.
- **Parallel conversion with ETA:** chapters are voiced at the same time, and the page shows progress and a time estimate.

How a job works: upload a PDF, EPUB or TXT. The job waits in the queue, then runs one book at a time. A PDF or TXT with **Skip Claude cleanup** ticked (the default) is free. Untick it to send the text to Claude; a run that goes to Claude pauses and shows the cost estimate, and you press **Approve and continue** or **Cancel**. Also choose **Even out the volume** and **Spoken credits** (both on by default). When it's done, the page shows the chapters to play and a download link for the `.m4b`.

Notes:
- Jobs are kept in memory. Finished audiobooks stay in `output/` and show up in the Library after a restart, but a job still running when you stop the server is lost.
- Uploads are stored in `uploads/` (git-ignored).
- Traffic is plain HTTP on your home network. Keep the password private and don't open the port to the internet.

## Rough costs

These are estimates. They depend on the book and on current prices, which the tool confirms before any paid call.

- **Text PDF or TXT (Claude cleanup):** Haiku 5.5 is $0.10 per million input tokens and $0.50 per million output tokens. A 300-page text book is roughly 250,000 tokens, so expect about **$0.10–0.20**. `--batch` halves that.
- **Scanned PDF:** images cost more input tokens per page, so expect about **$0.20–0.40** for a 300-page scan.
- **EPUB, basic cleanup, and all voice generation:** free. Kokoro runs locally, but it is CPU-heavy. A long book can take a while without a GPU.

The estimate printed before each run is the real number to go by.

## Development

```bash
uv run pytest
```

The tests generate their own sample EPUB and PDFs and use a fake voice engine, so they need no API key and no model download. Tests that build audio need ffmpeg and are skipped without it.

## Project layout

```text
src/book2audio/
  __main__.py         runs the command line tool (python -m book2audio)
  cli.py              command-line entry point (typer)
  pipeline.py         the steps, in order: extract, metadata, credits, voice, normalize, package
  detect.py           EPUB / text PDF / scanned PDF / TXT detection
  extract_epub.py     EPUB chapters via the table of contents, plus EPUB details and cover
  extract_pdf.py      PDF text, metadata and page images
  cleanup_claude.py   Claude cleanup, cache, batch mode, cost estimate, word-count check
  cleanup_basic.py    free regex cleanup (the default)
  chunking.py         sentence-safe chunking for Claude
  chapters.py         chapter markers, word counts and the chapter list
  models.py           Book and Chapter
  metadata.py         book details (file, book.yaml, flags) and the credit sentences
  book_details.py     edited title, author and colour for the library
  cover.py            cover art: lookup, generated covers, 1400 px square JPEG
  loudness.py         whole-book loudness measurement and gain (ffmpeg loudnorm)
  tts.py              TTS interface and Kokoro engine (Piper can be added here)
  voices.py           voice list, samples and blends
  timings.py          word timings for the read-along reader
  pronunciations.py   pronunciations.txt handling
  package.py          ffmpeg: silence, MP3s and the chaptered .m4b with tags and cover
  progress.py         progress and time estimate while voicing
  quotes.py           saved quotes, in quotes.json
  web/                web app: app.py (routes), jobs.py (queue), server.py (book2audio-web),
                      static/index.html (the page)
tests/                pytest suite
```

## Troubleshooting

- **`ffmpeg was not found`**: install it (see Setup) and open a new terminal.
- **`No ANTHROPIC_API_KEY found`**: check that `.env` is in the project folder and the key is on the `ANTHROPIC_API_KEY=` line. Or leave out `--with-claude` to use the free basic cleanup.
- **A chunk is flagged in `review.txt`**: open the matching section of the original book and compare it with `work/<book>/cleaned.txt`.
