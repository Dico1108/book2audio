"""Where the listener stopped in each book. Kept on the server so the phone and laptop agree."""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path


class ProgressStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict]:
        if not self._path.exists():
            return {}
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, dict]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self._path)

    def all(self) -> dict[str, dict]:
        with self._lock:
            return self._load()

    def set(self, stem: str, index: int, time_s: float, duration: float) -> dict:
        if index < 0 or not math.isfinite(time_s) or time_s < 0 or not math.isfinite(duration) or duration < 0:
            raise ValueError("Position must be a non-negative chapter number, time and duration.")
        entry = {
            "index": int(index),
            "time": float(time_s),
            "duration": float(duration),
            "at": int(time.time() * 1000),
        }
        with self._lock:
            data = self._load()
            data[stem] = entry
            self._save(data)
        return entry

    def remove(self, stem: str) -> None:
        with self._lock:
            data = self._load()
            if data.pop(stem, None) is not None:
                self._save(data)
