from __future__ import annotations

import wave
from pathlib import Path

import pytest

from app.metrics.base import EvaluationContext, EvaluationItem
from app.metrics.plugins import SilenceRatioPlugin


def test_silence_metadata_clamps_partial_final_frame(tmp_path: Path) -> None:
    audio_path = tmp_path / "partial-frame.wav"
    sample_count = 1_010
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(1_000)
        output.writeframes(b"\x00\x00" * sample_count)

    result = SilenceRatioPlugin().evaluate(
        EvaluationItem("sample", "reference", "en", audio_path.name, None, {}),
        EvaluationContext("local-cpu-lightweight", str(tmp_path)),
    )[0]

    assert result.value == 1.0
    assert result.metadata["leading_silence_seconds"] == pytest.approx(1.01)
    assert result.metadata["trailing_silence_seconds"] == pytest.approx(1.01)
    assert result.metadata["longest_silence_seconds"] == pytest.approx(1.01)
    assert result.metadata["silence_segments"] == [
        {"start_seconds": 0.0, "end_seconds": pytest.approx(1.01)}
    ]
