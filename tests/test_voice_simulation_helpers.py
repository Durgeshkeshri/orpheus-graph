"""The offline parts of the voice simulation example: resampling and transcripts."""

from __future__ import annotations

import importlib
from array import array

audio = importlib.import_module("examples.04_voice_simulation.audio")


def _pcm(samples: list[int]) -> bytes:
    return array("h", samples).tobytes()


def test_resample_changes_length_by_the_rate_ratio_and_keeps_a_constant_signal() -> None:
    out = array("h")
    out.frombytes(audio.resample(_pcm([1000] * 240), 24000, 16000))
    assert len(out) == 160
    assert set(out) == {1000}


def test_resample_same_rate_and_empty_input_are_unchanged() -> None:
    data = _pcm([1, 2, 3])
    assert audio.resample(data, 16000, 16000) == data
    assert audio.resample(b"", 24000, 16000) == b""


def test_transcript_merges_a_speakers_fragments_and_ignores_blank_ones() -> None:
    transcript = audio.Transcript()
    for role, text in [("agent", "Hello, "), ("agent", "am I "), ("agent", " "),
                       ("customer", "Yes."), ("agent", "Great.")]:
        transcript.add(role, text)
    transcript.note("orpheus", "tool {} -> ok")
    assert [(line["role"], line["text"]) for line in transcript.lines] == [
        ("agent", "Hello, am I "), ("customer", "Yes."), ("agent", "Great."),
        ("orpheus", "tool {} -> ok")]
    markdown = transcript.markdown("T")
    assert "**agent:** Hello, am I" in markdown and "_orpheus: tool" in markdown
