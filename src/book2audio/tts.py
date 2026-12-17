"""Text-to-speech behind a small interface, so another engine (e.g. Piper) can be added later."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

DEFAULT_VOICE = "bf_emma"  # the default female voice; see also bm_lewis for the default male voice
PAUSE_SECONDS = 0.4  # silence between TTS segments


@dataclass(frozen=True)
class SpokenWord:
    text: str     # the word as spoken (after pronunciation rules)
    start: float  # seconds into the chapter audio
    end: float


class TTSEngine(Protocol):
    sample_rate: int

    def synthesize(self, text: str, voice: str) -> np.ndarray:
        """Return mono float32 audio at sample_rate for the given text."""
        ...


class KokoroEngine:
    """Local neural voice from the `kokoro` package. Model weights download on first use."""

    sample_rate = 24_000
    reports_progress = True  # synthesize_timed() can report how many characters it has voiced

    def __init__(self) -> None:
        self._pipelines: dict[str, object] = {}

    def _pipeline(self, lang_code: str):
        if lang_code not in self._pipelines:
            from kokoro import KPipeline  # heavy import: torch is loaded here

            self._pipelines[lang_code] = KPipeline(lang_code=lang_code)
        return self._pipelines[lang_code]

    def synthesize(self, text: str, voice: str) -> np.ndarray:
        audio, _words = self.synthesize_timed(text, voice)
        return audio

    def synthesize_timed(self, text: str, voice: str,
                         on_progress: Callable[[int], None] | None = None) -> tuple[np.ndarray, list[SpokenWord]]:
        """Audio for the text, plus when each spoken word starts and ends (seconds into the audio).

        on_progress, if given, is called with the number of characters each piece of text covers.
        """
        # Kokoro voice names start with a language letter: 'a' = American English, 'b' = British.
        lang_code = voice[0] if voice[:1] in ("a", "b") else "a"
        pipeline = self._pipeline(lang_code)
        pause = np.zeros(int(self.sample_rate * PAUSE_SECONDS), dtype=np.float32)
        pieces: list[np.ndarray] = []
        words: list[SpokenWord] = []
        offset = 0.0  # seconds of audio written so far
        for result in pipeline(text, voice=voice, speed=1.0):
            if on_progress is not None:
                on_progress(len(getattr(result, "graphemes", "") or ""))
            if result.audio is None:
                continue
            array = result.audio.detach().cpu().numpy() if hasattr(result.audio, "detach") else np.asarray(result.audio)
            array = array.astype(np.float32).reshape(-1)
            # Kokoro gives word times relative to each chunk; shift them to the whole chapter.
            for token in result.tokens or []:
                if token.text and token.start_ts is not None and token.end_ts is not None:
                    words.append(SpokenWord(token.text, offset + token.start_ts, offset + token.end_ts))
            pieces.append(array)
            pieces.append(pause)
            offset += (len(array) + len(pause)) / self.sample_rate
        if not pieces:
            return np.zeros(0, dtype=np.float32), []
        return np.concatenate(pieces), words


def get_engine(name: str = "kokoro") -> TTSEngine:
    if name == "kokoro":
        return KokoroEngine()
    raise ValueError(f"Unknown TTS engine '{name}'. Available: kokoro")
