"""Your own edits to a book's title, author, voice label and cover colour.

They are kept in details.json next to book.json, so the generated book.json is never changed.
Books without a details.json show the values they were made with.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

FIELDS = ("title", "author", "voice_label", "color")
MAX_LENGTH = {"title": 200, "author": 200, "voice_label": 40}
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
FILE_NAME = "details.json"


def load(folder: Path) -> dict[str, str]:
    """The edits saved for one book. Only fields that have a value are returned."""
    path = folder / FILE_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return {key: data[key] for key in FIELDS if isinstance(data.get(key), str) and data[key]}


def update(folder: Path, changes: dict[str, str | None]) -> dict[str, str]:
    """Apply edits. A field left as None is not changed; an empty string removes the edit.

    Raises ValueError for a bad value, and saves nothing in that case.
    """
    current = load(folder)
    for key, raw in changes.items():
        if key not in FIELDS:
            raise ValueError(f"Unknown field: {key}")
        if raw is None:
            continue
        value = raw.strip()
        if not value:
            current.pop(key, None)
            continue
        if key == "color":
            if not COLOR_PATTERN.match(value):
                raise ValueError("The colour must look like #1d3557.")
            value = value.lower()
        elif len(value) > MAX_LENGTH[key]:
            raise ValueError(f"{key.replace('_', ' ').capitalize()} must be {MAX_LENGTH[key]} characters or fewer.")
        current[key] = value
    tmp = folder / (FILE_NAME + ".part")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(folder / FILE_NAME)  # atomic, like the other saved files
    return current
