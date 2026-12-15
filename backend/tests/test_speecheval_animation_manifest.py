from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "docs" / "animation" / "speecheval_metric_sequence.json"
REEL = ROOT / "apps" / "web" / "public" / "animation" / "speecheval-metric-reel.html"


def test_speecheval_animation_exercises_cpu_executor() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/generate_speecheval_animation.py"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
        check=True,
        capture_output=True,
        text=True,
    )
    assert "run:" in result.stdout
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    reel = REEL.read_text(encoding="utf-8")
    assert manifest["source"]["synthetic"] is True
    assert manifest["run"]["status"] == "COMPLETED"
    assert manifest["run"]["processed_items"] == 2
    assert manifest["evidence"]["audio_validation_successes"] == 2
    assert manifest["evidence"]["mock_wer_results"] == 2
    assert manifest["metrics"]["wer"]["statuses"] == ["MOCK"]
    assert manifest["metrics"]["pitch_prosody"]["statuses"] in (["ESTIMATED"], ["SKIPPED"])
    assert len(manifest["events"]) == 6
    assert "not live asr" in reel.lower()
    assert "const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)').matches" in reel
    assert "setPlaybackState(!reduceMotion)" in reel
