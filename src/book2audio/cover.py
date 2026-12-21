"""Cover art: find a picture for the book, and make it a square JPEG for the audio files."""

from __future__ import annotations

import io
import textwrap
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COVER_SIZE = 1400  # pixels, square
MP3_COVER_SIZE = 600  # every chapter MP3 carries its own copy, so it is kept small
SIDECAR_NAMES = ("cover.jpg", "cover.jpeg", "cover.png")
GENERATED_BACKGROUND = (34, 48, 60)
GENERATED_INK = (245, 240, 230)


def normalize_cover(data: bytes, size: int = COVER_SIZE) -> bytes:
    """A square JPEG of `size` pixels. The picture is fitted inside and padded, never cropped."""
    with Image.open(io.BytesIO(data)) as image:
        rgb = image.convert("RGB")
        rgb.thumbnail((size, size), Image.Resampling.LANCZOS)
        # Pad with the picture's average colour, so the padding blends in rather than showing a bar.
        background = rgb.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        canvas = Image.new("RGB", (size, size), background)
        canvas.paste(rgb, ((size - rgb.width) // 2, (size - rgb.height) // 2))
    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=92)
    return out.getvalue()


def _font(points: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=points)  # Pillow 10.1+ scales the built-in font
    except TypeError:
        return ImageFont.load_default()


def generated_cover(title: str, author: str, size: int = COVER_SIZE) -> bytes:
    """A plain cover with the title and author, for books that have no picture at all."""
    image = Image.new("RGB", (size, size), GENERATED_BACKGROUND)
    draw = ImageDraw.Draw(image)
    title_font = _font(size // 11)
    author_font = _font(size // 22)
    y = size * 0.32
    for line in textwrap.wrap(title or "Untitled", width=16) or [""]:
        left, top, right, bottom = draw.textbbox((0, 0), line, font=title_font)
        draw.text(((size - (right - left)) / 2, y), line, font=title_font, fill=GENERATED_INK)
        y += (bottom - top) * 1.25
    if author:
        for line in textwrap.wrap(author, width=28):
            left, top, right, bottom = draw.textbbox((0, 0), line, font=author_font)
            draw.text(((size - (right - left)) / 2, y + size * 0.05), line, font=author_font, fill=GENERATED_INK)
            y += (bottom - top) * 1.25
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=92)
    return out.getvalue()


def find_cover(input_path: Path, title: str, author: str, *,
               cover_flag: Path | None = None,
               epub_cover: bytes | None = None,
               pdf_first_page: Callable[[], bytes] | None = None) -> bytes:
    """The book's cover as a square JPEG, looked up in this order:

    1. the --cover file,
    2. cover.jpg / cover.png next to the input file,
    3. the cover the EPUB declares,
    4. the first page of a PDF,
    5. a generated text cover with the title and author.
    """
    if cover_flag is not None:
        return normalize_cover(Path(cover_flag).read_bytes())
    for name in SIDECAR_NAMES:
        sidecar = input_path.parent / name
        if sidecar.exists():
            return normalize_cover(sidecar.read_bytes())
    if epub_cover:
        try:
            return normalize_cover(epub_cover)
        except OSError:
            pass  # the file is not a picture Pillow can read; keep looking
    if pdf_first_page is not None:
        return normalize_cover(pdf_first_page())
    return generated_cover(title, author)
