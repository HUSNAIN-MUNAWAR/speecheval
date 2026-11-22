"""Run SpeechEval against real local Windows speech output and render evidence."""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs" / "animation" / "runtime-evidence"
VOICE = "Microsoft Zira Desktop"
SAMPLES = (
    {
        "sample_key": "sapi_001",
        "text": "Speech evaluation should be reproducible.",
    },
    {
        "sample_key": "sapi_002",
        "text": "Real local audio should remain traceable.",
    },
)
METRICS = (
    "audio_validation",
    "duration",
    "silence_ratio",
    "clipping",
    "loudness",
    "pitch_prosody",
    "speech_rate",
    "text_normalization",
    "wer",
    "cer",
    "performance",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def powershell_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def run_powershell(script: str) -> None:
    executable = shutil.which("pwsh") or shutil.which("powershell")
    if not executable:
        raise RuntimeError("PowerShell is required for the local System.Speech runtime.")
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    completed = subprocess.run(
        [executable, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip() or "unknown PowerShell error"
        raise RuntimeError(f"System.Speech synthesis failed: {detail}")


def synthesize_with_system_speech(text: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    script = f"""
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$installed = @($synth.GetInstalledVoices() | ForEach-Object {{ $_.VoiceInfo.Name }})
$requested = {powershell_quote(VOICE)}
if ($installed -notcontains $requested) {{ throw "Required installed voice '$requested' was not found." }}
$synth.SelectVoice($requested)
$synth.SetOutputToWaveFile({powershell_quote(str(output_path))})
$synth.Speak({powershell_quote(text)})
$synth.Dispose()
"""
    run_powershell(script)
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise RuntimeError(f"System.Speech did not create a non-empty WAV: {output_path}")


def wav_info(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as source:
        return {
            "channels": source.getnchannels(),
            "sample_width_bytes": source.getsampwidth(),
            "sample_rate": source.getframerate(),
            "frames": source.getnframes(),
            "duration_seconds": round(source.getnframes() / source.getframerate(), 6),
        }


def generate_audio() -> list[dict[str, Any]]:
    audio_dir = EVIDENCE / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for sample in SAMPLES:
        path = audio_dir / f"{sample['sample_key']}.wav"
        synthesize_with_system_speech(str(sample["text"]), path)
        rows.append(
            {
                **sample,
                "voice": VOICE,
                "audio_path": path,
                "audio_sha256": sha256(path),
                "bytes": path.stat().st_size,
                **wav_info(path),
            }
        )
    return rows


def run_real_executor(audio_rows: list[dict[str, Any]], runtime_root: Path) -> dict[str, Any]:
    database_path = runtime_root / "speecheval.db"
    os.environ["SPEECHEVAL_DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"
    os.environ["SPEECHEVAL_ARTIFACT_ROOT"] = str(runtime_root / "artifacts")
    os.environ["SPEECHEVAL_ENV"] = "test"
    os.environ["SPEECHEVAL_QUEUE_MODE"] = "inline"
    sys.path.insert(0, str(ROOT / "backend"))

    from sqlalchemy import select  # noqa: PLC0415
    from sqlalchemy.orm import sessionmaker  # noqa: PLC0415
    from app.artifacts.storage import LocalArtifactStorage  # noqa: PLC0415
    from app.db.base import Base  # noqa: PLC0415
    from app.db.session import SessionLocal, engine  # noqa: PLC0415
    from app.execution.runtime import create_evaluation_job  # noqa: PLC0415
    from app.models.entities import (  # noqa: PLC0415
        Dataset,
        DatasetItem,
        DatasetVersion,
        EvaluationCase,
        EvaluationEvent,
        EvaluationRun,
        ModelVersion,
        Project,
        SampleMetricResult,
        TTSModel,
        Workspace,
    )
    from app.workers.executor import execute_evaluation_job  # noqa: PLC0415

    Base.metadata.create_all(engine)
    storage = LocalArtifactStorage(runtime_root / "artifacts")
    db = SessionLocal()
    try:
        source_manifest = [
            {"sample_key": row["sample_key"], "text": row["text"], "voice": VOICE}
            for row in audio_rows
        ]
        source_hash = "sha256:" + hashlib.sha256(
            json.dumps(source_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        workspace = Workspace(name="Local Speech Runtime", slug="local-speech-runtime")
        project = Project(
            workspace=workspace,
            name="System Speech Evaluation",
            slug="system-speech-evaluation",
            description="Real local Windows System.Speech output evaluated by the SpeechEval worker.",
        )
        dataset = Dataset(
            project=project,
            name="System.Speech runtime samples",
            source="Windows System.Speech",
            language_coverage=["en-US"],
        )
        version = DatasetVersion(
            dataset=dataset,
            version="system-sapi-1",
            manifest_hash=source_hash,
            manifest_json={"samples": source_manifest, "source": "local-system-speech"},
            item_count=len(audio_rows),
        )
        items = []
        for row in audio_rows:
            artifact_key = f"generated/{row['sample_key']}.wav"
            storage.write_bytes(artifact_key, row["audio_path"].read_bytes(), "audio/wav")
            items.append(
                DatasetItem(
                    dataset_version=version,
                    item_key=row["sample_key"],
                    expected_text=row["text"],
                    normalized_expected_text=row["text"].lower(),
                    language="en-US",
                    generated_audio_ref=artifact_key,
                    metadata_json={
                        "source_adapter": "system-sapi",
                        "voice": VOICE,
                        "audio_sha256": row["audio_sha256"],
                    },
                )
            )
        model = TTSModel(
            project=project,
            name="Microsoft Zira Desktop",
            provider="Windows System.Speech",
            model_family="system-desktop-voice",
            license="Operating-system voice; local machine only",
            supported_languages=["en-US"],
        )
        model_version = ModelVersion(
            model=model,
            version="installed-local-voice",
            git_sha="not-applicable-system-component",
            docker_image_tag="not-containerized",
            configuration_json={
                "adapter": "system-sapi",
                "adapter_version": "1.0.0",
                "engine": "System.Speech.Synthesis.SpeechSynthesizer",
                "voice": VOICE,
                "voice_selection": "installed Windows desktop voice",
                "adapter_limitations": "OS voice, not a repository-trained neural checkpoint; no live ASR configured.",
            },
        )
        run = EvaluationRun(
            project=project,
            dataset_version=version,
            model_version=model_version,
            name="Real local System.Speech run",
            selected_metrics=list(METRICS),
            execution_profile_id="local-cpu-lightweight",
            total_items=len(items),
            immutable_manifest={},
        )
        db.add_all([workspace, project, dataset, version, *items, model, model_version, run])
        db.commit()
        db.refresh(run)
        job = create_evaluation_job(db, run)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        job_status = execute_evaluation_job(
            job.id,
            "system-sapi-runtime-worker",
            session_factory=factory,
            storage=storage,
        )
        db.expire_all()
        completed = db.get(EvaluationRun, run.id)
        results = list(
            db.scalars(
                select(SampleMetricResult)
                .join(EvaluationCase)
                .where(EvaluationCase.run_id == run.id)
                .order_by(EvaluationCase.sample_key, SampleMetricResult.metric_id)
            )
        )
        events = list(
            db.scalars(
                select(EvaluationEvent)
                .where(EvaluationEvent.run_id == run.id)
                .order_by(EvaluationEvent.sequence)
            )
        )
        result_rows = [
            {
                "sample_key": result.evaluation_case.sample_key,
                "metric_id": result.metric_id,
                "status": result.status.value,
                "value": result.value,
                "unit": result.unit,
                "warnings": result.warnings,
                "metadata": result.metadata_json,
            }
            for result in results
        ]
        aggregate = {
            metric_id: {
                "mean": values.get("mean"),
                "sample_count": values.get("sample_count"),
            }
            for metric_id, values in (completed.aggregate_metrics or {}).items()
        }
        return {
            "status": completed.status.value if completed else "UNKNOWN",
            "job_status": job_status.value,
            "run_id": str(run.id),
            "processed_items": completed.processed_items if completed else 0,
            "total_items": completed.total_items if completed else 0,
            "manifest": completed.immutable_manifest if completed else {},
            "aggregate_metrics": aggregate,
            "results": result_rows,
            "events": [
                {"sequence": event.sequence, "event_type": event.event_type, "stage": event.stage}
                for event in events
            ],
            "artifact_store": "temporary local content-addressable store",
        }
    finally:
        db.close()
        engine.dispose()


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def summarize(audio_rows: list[dict[str, Any]], runtime: dict[str, Any]) -> dict[str, Any]:
    statuses: dict[str, list[str]] = {}
    for row in runtime["results"]:
        statuses.setdefault(row["metric_id"], []).append(row["status"])
    unavailable = [metric_id for metric_id, values in statuses.items() if "UNAVAILABLE" in values]
    return {
        "schema_version": "1.0",
        "evidence_kind": "real_local_runtime",
        "generated_at_note": "Runtime timestamp is in the worker manifest; hashes below are the reproducibility boundary.",
        "source": {
            "adapter": "system-sapi",
            "engine": "System.Speech.Synthesis.SpeechSynthesizer",
            "voice": VOICE,
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "sample_count": len(audio_rows),
            "audio": [
                {
                    key: value
                    for key, value in row.items()
                    if key != "audio_path"
                }
                for row in audio_rows
            ],
        },
        "runtime": {
            "status": runtime["status"],
            "job_status": runtime["job_status"],
            "run_id": runtime["run_id"],
            "processed_items": runtime["processed_items"],
            "total_items": runtime["total_items"],
            "selected_metrics": list(METRICS),
            "metric_statuses": statuses,
            "unavailable_metrics": unavailable,
            "aggregate_metrics": runtime["aggregate_metrics"],
            "events": runtime["events"],
        },
        "claim_boundary": {
            "real": [
                "Windows System.Speech generated the preserved WAV artifacts.",
                "SpeechEval's real executor decoded those WAVs and persisted metric rows/events.",
                "Audio, duration, silence, clipping, loudness, pitch proxy, speech rate, normalization, and performance are measured from the captured run.",
            ],
            "not_claimed": [
                "This is an installed OS desktop voice, not a repository-trained neural checkpoint.",
                "WER/CER are UNAVAILABLE because no live ASR or authorized transcript was supplied.",
                "Pitch remains an estimated autocorrelation proxy; it is not naturalness or speaker quality.",
            ],
        },
    }


def load_waveform(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as source:
        raw = source.readframes(source.getnframes())
        width = source.getsampwidth()
        if width != 2:
            return []
    values = [int.from_bytes(raw[index:index + 2], "little", signed=True) / 32768 for index in range(0, len(raw), 2)]
    stride = max(1, len(values) // 720)
    return values[::stride][:720]


def render_video(summary: dict[str, Any], audio_rows: list[dict[str, Any]]) -> None:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    metrics = summary["runtime"]["aggregate_metrics"]
    duration = metrics.get("duration", {}).get("mean")
    loudness = metrics.get("loudness", {}).get("mean")
    clipping = metrics.get("clipping", {}).get("mean")
    unavailable = ", ".join(summary["runtime"]["unavailable_metrics"]) or "none"
    stages = [
        ("01  Synthesize", "Windows System.Speech generated the audio", f"voice: {VOICE}"),
        ("02  Capture", "The WAV artifacts are preserved and hashed", f"{len(audio_rows)} files · real bytes"),
        ("03  Validate", "The worker decoded PCM and checked the artifacts", f"{summary['runtime']['processed_items']}/{summary['runtime']['total_items']} samples"),
        ("04  Signal", "Signal plugins measured the captured waveforms", f"duration {duration:.3f}s · loudness {loudness:.2f} LUFS"),
        ("05  Clipping", "Peak and saturation checks ran on the audio", f"clipping ratio {clipping:.6f}"),
        ("06  Text", "Normalization and speech-rate baselines ran", "reference text only"),
        ("07  ASR boundary", "No live ASR transcript was supplied", f"WER/CER: {unavailable}"),
        ("08  Persist", "Manifest, events, metrics, and media were retained", f"run {summary['runtime']['status']}"),
    ]
    waveform = load_waveform(audio_rows[0]["audio_path"])
    output = EVIDENCE / "speecheval-real-runtime.mp4"
    poster = EVIDENCE / "speecheval-real-runtime-poster.png"
    writer = cv2.VideoWriter(str(output), cv2.VideoWriter_fourcc(*"mp4v"), 20, (1280, 720))
    if not writer.isOpened():
        raise RuntimeError("OpenCV could not open the MP4 writer.")
    try:
        for index, (title, detail, value) in enumerate(stages):
            for tick in range(32):
                frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                frame[:] = (9, 17, 30)
                cv2.rectangle(frame, (40, 34), (1240, 686), (24, 42, 66), 2)
                cv2.putText(frame, "SpeechEval - REAL LOCAL RUNTIME", (72, 88), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (149, 224, 255), 2, cv2.LINE_AA)
                cv2.putText(frame, "Captured Windows System.Speech output through the actual CPU worker", (72, 122), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (170, 185, 205), 1, cv2.LINE_AA)
                for card_index, (card_title, _, _) in enumerate(stages):
                    left = 72 + card_index * 145
                    color = (103, 211, 255) if card_index == index else (60, 87, 116)
                    cv2.rectangle(frame, (left, 154), (left + 128, 174), color, -1)
                    cv2.putText(frame, str(card_index + 1), (left + 58, 169), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (6, 20, 34), 1, cv2.LINE_AA)
                cv2.putText(frame, title, (72, 245), cv2.FONT_HERSHEY_SIMPLEX, 1.15, (236, 244, 255), 2, cv2.LINE_AA)
                cv2.putText(frame, detail, (72, 286), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (183, 199, 221), 1, cv2.LINE_AA)
                cv2.putText(frame, value, (72, 330), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (103, 211, 255), 2, cv2.LINE_AA)
                cv2.putText(frame, "sample: sapi_001 - preserved WAV waveform", (72, 390), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (170, 185, 205), 1, cv2.LINE_AA)
                if waveform:
                    points = []
                    for point_index, amplitude in enumerate(waveform):
                        x = 72 + int(point_index * 1120 / max(1, len(waveform) - 1))
                        y = 520 - int(max(-1.0, min(1.0, amplitude)) * 82)
                        points.append((x, y))
                    cv2.polylines(frame, [np.asarray(points, dtype=np.int32)], False, (99, 204, 244), 1, cv2.LINE_AA)
                cv2.line(frame, (72, 520), (1192, 520), (49, 72, 99), 1)
                cv2.putText(frame, "No decorative detections - no fabricated score - exact claim boundary in REAL_RUNTIME.md", (72, 634), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (149, 167, 191), 1, cv2.LINE_AA)
                writer.write(frame)
                if index == 0 and tick == 0:
                    cv2.imwrite(str(poster), frame)
    finally:
        writer.release()


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    audio_rows = generate_audio()
    with tempfile.TemporaryDirectory(prefix="speecheval-real-runtime-") as temporary:
        runtime = run_real_executor(audio_rows, Path(temporary))
    summary = summarize(audio_rows, runtime)
    (EVIDENCE / "speecheval-real-runtime-summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (EVIDENCE / "speecheval-real-runtime-manifest.json").write_text(
        json.dumps(runtime["manifest"], indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8"
    )
    write_csv(
        EVIDENCE / "speecheval-real-runtime-metrics.csv",
        runtime["results"],
        ["sample_key", "metric_id", "status", "value", "unit", "warnings", "metadata"],
    )
    write_csv(
        EVIDENCE / "speecheval-real-runtime-audio.csv",
        [{key: value for key, value in row.items() if key != "audio_path"} for row in audio_rows],
        ["sample_key", "text", "voice", "audio_sha256", "bytes", "channels", "sample_width_bytes", "sample_rate", "frames", "duration_seconds"],
    )
    (EVIDENCE / "speecheval-real-runtime-reproducibility.json").write_text(
        json.dumps(
            {
                "source_voice": VOICE,
                "audio_sha256": {row["sample_key"]: row["audio_sha256"] for row in audio_rows},
                "audio_sample_rates": {row["sample_key"]: row["sample_rate"] for row in audio_rows},
                "source_text_sha256": hashlib.sha256(
                    json.dumps([row["text"] for row in audio_rows], separators=(",", ":")).encode("utf-8")
                ).hexdigest(),
                "note": "Reruns must be compared by preserved audio and metric hashes; worker timing and manifest timestamps are environment-dependent.",
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    render_video(summary, audio_rows)
    print(f"run: {summary['runtime']['status']} · {summary['runtime']['processed_items']}/{summary['runtime']['total_items']} samples")
    print(f"voice: {VOICE} · audio artifacts: {len(audio_rows)}")
    print(f"unavailable metrics: {', '.join(summary['runtime']['unavailable_metrics']) or 'none'}")
    print(f"wrote {EVIDENCE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
