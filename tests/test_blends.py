"""Voice blends: two or more Kokoro voices averaged into one voice."""

from pathlib import Path

from fastapi.testclient import TestClient

from book2audio.pipeline import RunOptions
from book2audio.voices import (
    BLEND_PAIRS,
    VOICE_BY_NAME,
    VOICES,
    is_known_voice,
    resolve_voice,
    sample_path,
    sample_url,
)
from book2audio.web.app import create_app
from book2audio.web.jobs import JobManager


def test_preset_blends_are_in_the_voice_list_with_their_labels():
    blends = [v for v in VOICES if v.blend]
    assert len(blends) == len(BLEND_PAIRS)
    emma = VOICE_BY_NAME["bf_emma,bf_isabella"]
    assert emma.label == "Emma + Isabella"
    assert emma.accent == "British" and emma.gender == "Female"


def test_valid_blend_resolves_and_single_voice_is_not_a_blend():
    blend = resolve_voice("am_adam,am_michael")
    assert blend is not None and blend.blend
    assert blend.name == "am_adam,am_michael"
    assert blend.accent == "American" and blend.gender == "Male"
    single = resolve_voice("bm_george")
    assert single is not None and not single.blend


def test_invalid_blends_are_refused():
    assert resolve_voice("bf_emma,nobody") is None            # unknown voice
    assert resolve_voice("bf_emma,bf_emma") is None           # same voice twice
    assert resolve_voice("bf_emma,am_heart") is None          # mixed accent
    assert resolve_voice("bf_emma,bm_lewis") is None          # mixed gender
    assert resolve_voice("bf_emma,bf_isabella,bm_lewis") is None
    assert resolve_voice("") is None
    assert not is_known_voice("bf_emma,bm_lewis")


def test_blend_samples_use_a_file_name_without_a_comma(tmp_path: Path):
    path = sample_path(tmp_path, "bf_emma,bf_isabella")
    assert path.name == "bf_emma+bf_isabella.mp3"
    assert sample_url("bf_emma,bf_isabella") == "voice_samples/bf_emma+bf_isabella.mp3"


def test_api_marks_blends_and_jobs_accept_them(tmp_path: Path):
    manager = JobManager(lambda: None, tmp_path / "uploads", RunOptions(), start_worker=False)
    client = TestClient(create_app(manager, tmp_path / "output", password=None))
    voices = client.get("/api/voices").json()
    blend_rows = [v for v in voices if v["blend"]]
    assert blend_rows and all("," in v["name"] for v in blend_rows)
    assert all(v["blend"] is False for v in voices if "," not in v["name"])

    assert manager.submit("book.txt", b"Hello there.", voice="bf_emma,bf_isabella") is not None
    try:
        manager.submit("book.txt", b"Hello there.", voice="bf_emma,bm_lewis")
    except ValueError:
        pass
    else:
        raise AssertionError("a mixed-gender blend was accepted")
