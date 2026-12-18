"""Chapter titles, book details, cover art and pauses: the pieces added for the audiobook metadata work."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from ebooklib import epub
from PIL import Image

from book2audio import cover, pipeline
from book2audio.chapters import split_chapters, take_book_line
from book2audio.extract_epub import extract_epub
from book2audio.metadata import load_book_yaml, resolve_metadata
from book2audio.models import Book, Chapter
from book2audio.package import make_silence
from book2audio.pipeline import RunOptions, _drop_repeated_title, build_audiobook, synthesize_chapters

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


def _png(color=(200, 30, 30), size=(300, 500)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


# ---- chapter titles -------------------------------------------------------

def test_marker_without_title_becomes_chapter_number():
    text = "<<<CHAPTER: Prologue>>>\n\nFirst words.\n\n<<<CHAPTER:>>>\n\nSecond words.\n"
    titles = [c.title for c in split_chapters(text, "Book")]
    assert titles == ["Prologue", "Chapter 2"]


def test_book_line_is_taken_out_of_the_text():
    found, rest = take_book_line("<<<BOOK: The Long Road | Ada Tester>>>\n\nChapter text.")
    assert found == ("The Long Road", "Ada Tester")
    assert "<<<BOOK" not in rest and rest.startswith("Chapter text.")


def test_no_book_line_means_nothing_found():
    assert take_book_line("Just text.") == (None, "Just text.")


def test_repeated_heading_is_not_spoken_twice():
    assert _drop_repeated_title("Chapter One\n\nIt was quiet.", "Chapter One") == "It was quiet."
    assert _drop_repeated_title("It was quiet.", "Chapter One") == "It was quiet."


# ---- EPUB: TOC titles, matter to skip, metadata and cover ----------------

def _epub_with_extras(path: Path) -> Path:
    book = epub.EpubBook()
    book.set_identifier("book2audio-details")
    book.set_title("The Storm Book")
    book.set_language("en")
    book.add_author("Ada Tester")
    book.add_metadata("DC", "date", "1932-05-01")
    book.add_metadata("DC", "description", "<p>A <b>storm</b> comes.</p>")
    book.add_metadata("DC", "subject", "Fiction")
    book.set_cover("cover.png", _png())

    copyright_page = epub.EpubHtml(title="Copyright", file_name="copy.xhtml", lang="en")
    copyright_page.content = "<html><body><p>Copyright 1932. All rights reserved.</p></body></html>"
    part = epub.EpubHtml(title="Part Two", file_name="part2.xhtml", lang="en")
    part.content = "<html><body><h1>Part Two</h1></body></html>"
    storm = epub.EpubHtml(title="The Storm", file_name="storm.xhtml", lang="en")
    storm.content = "<html><body><h1>The Storm</h1><p>The wind rose before dawn.</p></body></html>"
    for item in (copyright_page, part, storm):
        book.add_item(item)
    book.toc = (
        epub.Link("copy.xhtml", "Copyright", "c0"),
        (epub.Section("Part Two"), [epub.Link("part2.xhtml", "Part Two", "p2"),
                                    epub.Link("storm.xhtml", "The Storm", "s1")]),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", copyright_page, part, storm]
    epub.write_epub(str(path), book)
    return path


def test_epub_titles_skip_matter_and_metadata(tmp_path):
    book = extract_epub(_epub_with_extras(tmp_path / "storm.epub"))
    # The part divider and the chapter are on separate pages here, so they are two chapters.
    assert [c.title for c in book.chapters] == ["Part Two", "The Storm"]
    assert "wind rose" in book.chapters[1].text
    assert book.year == "1932"
    assert book.description == "A storm comes."  # HTML stripped
    assert book.genre == "Fiction"
    assert book.cover_image is not None and book.cover_image[:4] == b"\x89PNG"


# ---- book details priority -----------------------------------------------

def test_flags_beat_book_yaml_beat_detected(tmp_path):
    source = tmp_path / "book.epub"
    source.write_bytes(b"")
    (tmp_path / "book.yaml").write_text("author: From YAML\nyear: 1999\ngenre: Essays\n", encoding="utf-8")
    detected = Book(title="Detected", author="Detected Author", year="1932", genre="Fiction")
    meta = resolve_metadata(detected, source, "bm_lewis", {"author": "From Flag", "year": None})
    assert meta.title == "Detected"          # nothing overrides it
    assert meta.author == "From Flag"        # flag beats yaml
    assert meta.year == "1999"               # yaml beats detected, and the empty flag is ignored
    assert meta.genre == "Essays"
    assert meta.narrator == "Kokoro – bm_lewis"


def test_book_yaml_rejects_unknown_fields(tmp_path):
    (tmp_path / "book.yaml").write_text("isbn: 123\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown field"):
        load_book_yaml(tmp_path / "book.yaml")


# ---- cover art ------------------------------------------------------------

def test_cover_is_square_jpeg_padded_not_cropped():
    wide = cover.normalize_cover(_png(size=(800, 200)))
    image = Image.open(io.BytesIO(wide))
    assert image.format == "JPEG" and image.size == (1400, 1400)
    # The picture is fitted inside a square, so the whole width is kept (nothing is cut off).
    assert image.getpixel((700, 700))[0] > 150  # the red picture sits in the middle


def test_generated_cover_is_square():
    data = cover.generated_cover("A Very Long Title That Wraps Over Several Lines", "Ada Tester")
    assert Image.open(io.BytesIO(data)).size == (1400, 1400)


def test_cover_lookup_order(tmp_path):
    source = tmp_path / "book.epub"
    source.write_bytes(b"")
    (tmp_path / "cover.png").write_bytes(_png(color=(0, 0, 255)))
    flag = tmp_path / "flag.png"
    flag.write_bytes(_png(color=(0, 255, 0)))
    from_flag = cover.find_cover(source, "T", "A", cover_flag=flag, epub_cover=_png())
    from_sidecar = cover.find_cover(source, "T", "A", epub_cover=_png())
    assert from_flag != from_sidecar
    (tmp_path / "cover.png").unlink()
    from_epub = cover.find_cover(source, "T", "A", epub_cover=_png())
    assert from_epub != from_sidecar


# ---- silence and pauses ----------------------------------------------------

@needs_ffmpeg
def test_silence_matches_voice_format(tmp_path):
    path = make_silence(tmp_path / "gap.wav", 1.5, 24_000)
    info = sf.info(str(path))
    assert info.samplerate == 24_000 and info.channels == 1
    assert abs(info.frames / info.samplerate - 1.5) < 0.01


def test_title_pause_is_added_after_the_title(tmp_path, monkeypatch):
    class Tone:
        sample_rate = 24_000

        def synthesize(self, text, voice):
            return np.full(int(self.sample_rate * 0.2), 0.1, dtype=np.float32)

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    book = Book(title="B", author="A", chapters=[Chapter(title="One", text="Some words here.")])
    chapters, words = synthesize_chapters(book, Tone(), "af_heart", tmp_path / "wav", [], lambda m: None,
                                          title_pause=1.0)
    info = sf.info(str(chapters[0].wav))
    # 0.2 s spoken title + 1.0 s title pause + 0.2 s body (one part each).
    assert abs(info.frames / info.samplerate - 1.4) < 0.02


@needs_ffmpeg
def test_m4b_has_tags_cover_chapter_pauses_and_chapter_list(sample_epub, fake_engine, tmp_path):
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        pytest.skip("ffprobe is not installed")
    cover_file = tmp_path / "mycover.png"
    cover_file.write_bytes(_png())
    opts = RunOptions(
        pronunciations=tmp_path / "none.txt", work_root=tmp_path / "work", output_root=tmp_path / "output",
        chapter_pause=2.0, cover=cover_file, credits=False,
        metadata={"title": "Chosen Title", "narrator": "Test Narrator", "year": "2001"},
    )
    m4b = build_audiobook(sample_epub, fake_engine, opts, lambda q: True, lambda m: None)

    # Chapter list saved before voicing.
    listing = json.loads((tmp_path / "work" / sample_epub.stem / "chapters.json").read_text(encoding="utf-8"))
    assert [c["title"] for c in listing["chapters"]] == ["Chapter One", "Chapter Two"]

    probe = json.loads(subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-show_chapters", "-of", "json", str(m4b)],
        capture_output=True, text=True, check=True).stdout)
    tags = {k.lower(): v for k, v in probe["format"].get("tags", {}).items()}
    assert tags.get("title") == "Chosen Title"
    assert tags.get("album") == "Chosen Title"
    assert tags.get("composer") == "Test Narrator"
    assert tags.get("date") == "2001"
    cover_streams = [s for s in probe["streams"] if s.get("disposition", {}).get("attached_pic")]
    assert len(cover_streams) == 1

    chapters = probe["chapters"]
    assert [c["tags"]["title"] for c in chapters] == ["Chapter One", "Chapter Two"]
    # FakeEngine makes 0.25 s per part. Chapter One = title 0.25 + title pause 1.0 + body 0.25 = 1.5 s.
    # Chapter Two starts after that plus the 2 s chapter pause. (ffprobe stretches a chapter's end to the
    # next start, so the start times are the reliable numbers.)
    assert abs(float(chapters[1]["start_time"]) - 3.5) < 0.05
