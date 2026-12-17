"""The voices the web app offers, and short sample clips of each one.

Only English voices are listed. The Kokoro engine handles English ('a' American, 'b' British);
other languages would need their own text front-end, so they are left out on purpose.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import soundfile as sf

from .package import wav_to_mp3

SAMPLE_TEXT = (
    "Hello. This is a short sample of how this voice reads your books. "
    "Every chapter you convert will sound like this."
)
SAMPLE_DIRNAME = "voice_samples"


@dataclass(frozen=True)
class Voice:
    name: str     # Kokoro voice id, e.g. "am_michael"
    label: str    # shown to the user
    accent: str   # "American" or "British"
    gender: str   # "Female" or "Male"


def _voice(name: str) -> Voice:
    accent = "British" if name[0] == "b" else "American"
    gender = "Female" if name[1] == "f" else "Male"
    label = name.split("_", 1)[1].replace("_", " ").title()
    return Voice(name=name, label=label, accent=accent, gender=gender)


VOICE_NAMES = (
    "af_heart", "af_alloy", "af_aoede", "af_bella", "af_jessica", "af_kore", "af_nicole",
    "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx",
    "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
    "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
)
VOICES: tuple[Voice, ...] = tuple(_voice(n) for n in VOICE_NAMES)
VOICE_BY_NAME = {v.name: v for v in VOICES}


def is_known_voice(name: str) -> bool:
    return name in VOICE_BY_NAME


def sample_path(out_root: Path, voice: str) -> Path:
    return out_root / SAMPLE_DIRNAME / f"{voice}.mp3"


def sample_url(voice: str) -> str:
    """Path relative to the output folder, as the web app's file route expects."""
    return f"{SAMPLE_DIRNAME}/{voice}.mp3"


def make_samples(engine, out_root: Path, log: Callable[[str], None] = print) -> list[Path]:
    """Create a sample MP3 for every voice that does not have one yet. Returns the new files."""
    folder = out_root / SAMPLE_DIRNAME
    folder.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for voice in VOICES:
        mp3 = sample_path(out_root, voice.name)
        if mp3.exists():
            continue
        log(f"Making sample for {voice.name}...")
        audio = engine.synthesize(SAMPLE_TEXT, voice.name)
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "sample.wav"
            sf.write(wav, audio, engine.sample_rate)
            wav_to_mp3(wav, mp3, voice.label, "book2audio voice sample", 1)
        made.append(mp3)
    return made


if __name__ == "__main__":  # python -m book2audio.voices
    import argparse

    from .tts import get_engine

    parser = argparse.ArgumentParser(description="Create voice sample clips for the web app.")
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    args = parser.parse_args()
    created = make_samples(get_engine("kokoro"), args.output_dir)
    print(f"Created {len(created)} sample(s) in {args.output_dir / SAMPLE_DIRNAME}")
