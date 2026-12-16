"""Text-to-speech behind a small interface, so another engine (e.g. Piper) can be added later."""

from __future__ import annotations

from typing import Protocol

import numpy as np

DEFAULT_VOICE = "af_heart"
PAUSE_SECONDS = 0.4  # silence between TTS segments


class TTSEngine(Protocol):
    sample_rate: int

    def synthesize(self, text: str, voice: str) -> np.ndarray:
        """Return mono float32 audio at sample_rate for the given text."""
        ...


class KokoroEngine:
    """Local neural voice from the `kokoro` package. Model weights download on first use."""

    sample_rate = 24_000

    def __init__(self) -> None:
        self._pipelines: dict[str, object] = {}

    def _pipeline(self, lang_code: str):
        if lang_code not in self._pipelines:
            from kokoro import KPipeline  # heavy import: torch is loaded here

            self._pipelines[lang_code] = KPipeline(lang_code=lang_code)
        return self._pipelines[lang_code]

    def synthesize(self, text: str, voice: str) -> np.ndarray:
        # Kokoro voice names start with a language letter: 'a' = American English, 'b' = British.
        lang_code = voice[0] if voice[:1] in ("a", "b") else "a"
        pipeline = self._pipeline(lang_code)
        pause = np.zeros(int(self.sample_rate * PAUSE_SECONDS), dtype=np.float32)
        pieces: list[np.ndarray] = []
        for _graphemes, _phonemes, audio in pipeline(text, voice=voice, speed=1.0):
            array = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
            pieces.append(array.astype(np.float32).reshape(-1))
            pieces.append(pause)
        if not pieces:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(pieces)


def get_engine(name: str = "kokoro") -> TTSEngine:
    if name == "kokoro":
        return KokoroEngine()
    raise ValueError(f"Unknown TTS engine '{name}'. Available: kokoro")
