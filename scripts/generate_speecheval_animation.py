"""Generate a reproducible SpeechEval CPU-metrics and regression reference reel."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "demo" / "animation_fixture.synthetic.json"
MANIFEST = ROOT / "docs" / "animation" / "speecheval_metric_sequence.json"
REEL = ROOT / "apps" / "web" / "public" / "animation" / "speecheval-metric-reel.html"


def write_synthetic_wav(storage, key: str, frequency_hz: float, tone_seconds: float, clipped: bool) -> str:
    rate = 16_000
    prefix = int(rate * 0.08)
    tone = int(rate * tone_seconds)
    suffix = int(rate * 0.08)
    samples = [0.0] * prefix
    samples.extend(0.42 * math.sin(2 * math.pi * frequency_hz * index / rate) for index in range(tone))
    samples.extend([0.0] * suffix)
    if clipped:
        samples[prefix + tone // 2:prefix + tone // 2 + 12] = [1.0] * 12
    path = storage.resolve(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(b"".join(int(max(-1, min(1, sample)) * 32767).to_bytes(2, "little", signed=True) for sample in samples))
    return key


def build_manifest() -> dict[str, object]:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    runtime = tempfile.TemporaryDirectory(prefix="speecheval-animation-")
    runtime_path = Path(runtime.name)
    os.environ["SPEECHEVAL_DATABASE_URL"] = f"sqlite:///{(runtime_path / 'speecheval.db').as_posix()}"
    os.environ["SPEECHEVAL_ARTIFACT_ROOT"] = str(runtime_path / "artifacts")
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
        Artifact, Dataset, DatasetItem, DatasetVersion, EvaluationCase, EvaluationEvent,
        EvaluationRun, ModelVersion, Project, SampleMetricResult, TTSModel, Workspace,
    )
    from app.workers.executor import execute_evaluation_job  # noqa: PLC0415

    db = None
    try:
        Base.metadata.create_all(engine)
        storage = LocalArtifactStorage(runtime_path / "artifacts")
        db = SessionLocal()
        workspace = Workspace(name="Synthetic Speech Lab", slug="synthetic-speech-lab", is_demo=True)
        project = Project(workspace=workspace, name="CPU Signal Reference", slug="cpu-signal-reference", is_demo=True)
        dataset = Dataset(project=project, name="Synthetic PCM Fixture", language_coverage=["en"], is_demo=True, source="committed synthetic fixture")
        source_bytes = FIXTURE.read_bytes()
        version = DatasetVersion(dataset=dataset, version="1.0", manifest_hash="sha256:" + hashlib.sha256(source_bytes).hexdigest(), manifest_json=fixture, item_count=len(fixture["samples"]))
        items = []
        for sample in fixture["samples"]:
            audio_ref = write_synthetic_wav(storage, f"samples/{sample['sample_key']}.wav", sample["frequency_hz"], sample["tone_seconds"], sample["clipped"])
            items.append(DatasetItem(dataset_version=version, item_key=sample["sample_key"], expected_text=sample["text"], normalized_expected_text=sample["text"].lower(), language="en", generated_audio_ref=audio_ref, metadata_json={"mock_transcript": sample["mock_transcript"], "synthetic": True}))
        model = TTSModel(project=project, name=fixture["model"]["name"], provider="artifact-only", model_family="deterministic-sine", license="Synthetic fixture", is_demo=True)
        model_version = ModelVersion(model=model, version=fixture["model"]["version"], git_sha="synthetic-fixture", docker_image_tag="artifact-only:fixture")
        run = EvaluationRun(project=project, dataset_version=version, model_version=model_version, name="Synthetic CPU metric run", selected_metrics=fixture["metrics"], execution_profile_id=fixture["profile"], total_items=len(items), immutable_manifest={}, is_demo=True)
        db.add_all([workspace, project, dataset, version, *items, model, model_version, run])
        db.commit()
        db.refresh(run)
        job = create_evaluation_job(db, run)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        job_status = execute_evaluation_job(job.id, "animation-worker", session_factory=factory, storage=storage)
        db.expire_all()
        completed = db.get(EvaluationRun, run.id)
        results = list(db.scalars(select(SampleMetricResult).join(EvaluationCase).where(EvaluationCase.run_id == run.id)))
        events = list(db.scalars(select(EvaluationEvent).where(EvaluationEvent.run_id == run.id).order_by(EvaluationEvent.sequence)))
        artifacts = list(db.scalars(select(Artifact).where(Artifact.run_id == run.id)))
        metric_summary: dict[str, dict[str, object]] = {}
        for metric_id in fixture["metrics"]:
            rows = [row for row in results if row.metric_id == metric_id]
            values = [float(row.value) for row in rows if row.value is not None]
            statuses = sorted({row.status.value for row in rows})
            metric_summary[metric_id] = {"statuses": statuses, "sample_count": len(rows), "mean": round(sum(values) / len(values), 6) if values and metric_id != "performance" else None, "unit": rows[0].unit if rows else None, "environment_dependent": metric_id == "performance"}
        completed_status = completed.status.value if completed else "UNKNOWN"
        audio_ok = sum(1 for row in results if row.metric_id == "audio_validation" and row.status.value == "SUCCESS")
        wer_mock = sum(1 for row in results if row.metric_id == "wer" and row.status.value == "MOCK")
        clipped_samples = sum(1 for row in results if row.metric_id == "clipping" and row.metadata_json.get("clipping_sample_count", 0) > 0)
        return {
            "schema_version": "1.0",
            "fixture": fixture["fixture_id"],
            "source": {"path": FIXTURE.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(source_bytes).hexdigest(), "synthetic": True, "sample_count": len(items), "audio_format": "mono PCM16 WAV at 16 kHz"},
            "model": {"name": fixture["model"]["name"], "version": fixture["model"]["version"], "adapter": "artifact-only", "execution_profile": fixture["profile"], "claim_boundary": "CPU metric evidence only; mock/manual WER, estimated-or-skipped pitch/loudness fallbacks, and performance telemetry are explicitly labeled."},
            "run": {"status": completed_status, "job_status": job_status.value, "processed_items": completed.processed_items if completed else 0, "total_items": completed.total_items if completed else 0, "metric_count": len(fixture["metrics"]), "event_count": len(events), "manifest_artifact_count": len(artifacts)},
            "metrics": metric_summary,
            "evidence": {"audio_validation_successes": audio_ok, "mock_wer_results": wer_mock, "samples_with_clipping": clipped_samples, "artifact_storage": "content-addressable local storage", "manifest_version": "2.0"},
            "events": [
                {"id": "fixture", "short": "Fixture", "title": "Synthetic PCM samples are staged", "detail": "Two authorized, deterministic mono WAV samples are written into the content-addressable artifact store with a committed source manifest.", "metric": f"{len(items)} samples · 16 kHz PCM16", "status": "ready"},
                {"id": "validate", "short": "Validate", "title": "Audio validation checks the signal", "detail": "The real worker runs PCM decode, sample rate, channel, duration, checksum, and corruption checks before downstream metrics.", "metric": f"{audio_ok}/{len(items)} samples passed", "status": "success"},
                {"id": "signal", "short": "Signal", "title": "Acoustic metrics inspect the waveform", "detail": "Duration, silence ratio, clipping, loudness, and CPU pitch/prosody metrics are persisted with status and limitations.", "metric": f"{clipped_samples} sample with intentional clipping", "status": "measured"},
                {"id": "text", "short": "Text", "title": "Text and transcript metrics stay labeled", "detail": "Speech rate and normalization are deterministic; WER/CER use the repository's explicit mock/manual transcript adapter, not live ASR.", "metric": f"WER mock results {wer_mock} · CER mock results {sum(1 for row in results if row.metric_id == 'cer' and row.status.value == 'MOCK')}", "status": "labeled"},
                {"id": "aggregate", "short": "Aggregate", "title": "The worker aggregates per-sample evidence", "detail": "The actual executor persists sample results, aggregate means, lifecycle events, and a frozen v2 manifest artifact.", "metric": f"{len(fixture['metrics'])} metrics · {len(events)} events", "status": completed_status},
                {"id": "boundary", "short": "Boundary", "title": "Regression claims require comparable evidence", "detail": "The reference artifact preserves dataset, model, profile, metric versions, hashes, and explicit unavailable/mock/estimated states before comparison.", "metric": "artifact-backed · no invented quality score", "status": "guarded"},
            ],
        }
    finally:
        if db is not None:
            db.close()
        engine.dispose()
        runtime.cleanup()


def render_reel(manifest: dict[str, object]) -> str:
    payload = json.dumps(manifest, indent=2, sort_keys=True).replace("</", "<\\/")
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>SpeechEval — CPU metric reference reel</title><style>
:root{color-scheme:dark;--ink:#edf4ff;--muted:#9cafc8;--line:#294467;--accent:#6fd7ff;--violet:#aa9bff}*{box-sizing:border-box}body{margin:0;min-width:320px;background:radial-gradient(circle at 84% 0,#203b68 0,#0b1424 55%,#05080e 100%);color:var(--ink);font:15px/1.5 Inter,ui-sans-serif,system-ui,sans-serif}main{max-width:1180px;margin:auto;padding:42px 28px 34px}.eyebrow{color:var(--accent);font-size:12px;font-weight:800;letter-spacing:.14em;text-transform:uppercase}h1{max-width:860px;margin:8px 0 10px;font-size:clamp(28px,5vw,54px);line-height:1.02;letter-spacing:-.045em}.lede{max-width:800px;margin:0;color:var(--muted);font-size:17px}.stage{margin-top:34px;overflow:hidden;border:1px solid var(--line);border-radius:22px;background:linear-gradient(145deg,rgba(20,47,80,.94),rgba(5,12,23,.98));box-shadow:0 22px 60px rgba(0,0,0,.3)}svg{display:block;width:100%;height:auto;min-height:300px}.route{fill:none;stroke:#355b83;stroke-width:4;stroke-linecap:round;stroke-dasharray:7 12}.station circle{fill:#071322;stroke:#52749e;stroke-width:3;transition:fill .25s,stroke .25s,transform .25s;transform-origin:center}.station text{fill:#a7bdd6;font-size:14px;text-anchor:middle}.station .index{fill:#dbeaff;font-size:13px;font-weight:800}.station.active circle{fill:#164d70;stroke:var(--accent);transform:scale(1.1)}.station.active text{fill:var(--ink)}.station.done circle{fill:#1d3f62;stroke:#7d9fc6}.token{fill:var(--accent);stroke:#e3f8ff;stroke-width:3;filter:drop-shadow(0 0 12px rgba(111,215,255,.65))}.token-label{fill:#062034;font-size:10px;font-weight:900;text-anchor:middle}.panel{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:18px;align-items:end;padding:22px 24px 24px;border-top:1px solid var(--line)}.panel h2{margin:0 0 3px;font-size:24px;letter-spacing:-.02em}.panel p{margin:0;color:var(--muted)}.metric{color:var(--accent);font-size:13px;font-weight:800;text-align:right}.controls{display:flex;gap:8px;margin-top:16px}button{border:1px solid #527a9f;border-radius:999px;padding:9px 15px;background:#13365a;color:var(--ink);font:inherit;cursor:pointer}button:hover,button:focus-visible{border-color:var(--accent);outline:2px solid rgba(111,215,255,.35);outline-offset:2px}.timeline{display:grid;grid-template-columns:repeat(3,minmax(120px,1fr));gap:7px;margin-top:18px}.timeline button{min-height:60px;border-radius:12px;padding:8px;color:var(--muted);text-align:left;font-size:12px}.timeline button[aria-current=step]{border-color:var(--accent);background:#174c70;color:var(--ink)}.timeline strong{display:block;color:inherit;font-size:11px;text-transform:uppercase;letter-spacing:.08em}.disclaimer{margin-top:20px;color:var(--muted);font-size:12px}@media(max-width:760px){main{padding:28px 16px}.panel{grid-template-columns:1fr}.metric{text-align:left}.timeline{grid-template-columns:repeat(2,minmax(0,1fr))}svg{min-height:420px}}@media(prefers-reduced-motion:reduce){*,*::before,*:after{transition-duration:.01ms!important;animation-duration:.01ms!important;animation-iteration-count:1!important}}
</style></head><body><main><div class="eyebrow">SpeechEval · production reference reel</div><h1>Measure the waveform. Preserve the evidence.</h1><p class="lede">A CPU-first evaluation run makes audio quality, transcript adapters, aggregation, and comparison boundaries visible — with every unavailable or estimated result labeled.</p><section class="stage" aria-label="Animated SpeechEval metric sequence"><svg viewBox="0 0 1210 390" role="img" aria-labelledby="diagram-title diagram-description"><title id="diagram-title">SpeechEval metric stages</title><desc id="diagram-description">A token travels through synthetic fixture, validation, signal metrics, text metrics, aggregation, and evidence boundaries.</desc><path class="route" d="M80 190 C220 82 360 82 510 190 S800 298 1130 100"></path><g id="stations"></g><g aria-hidden="true"><circle id="token" class="token" cx="80" cy="190" r="22"></circle><text id="token-label" class="token-label" x="80" y="194">RUN</text></g></svg><div class="panel" aria-live="polite"><div><h2 id="event-title"></h2><p id="event-detail"></p></div><div id="event-metric" class="metric"></div></div></section><div class="controls"><button id="toggle" type="button">Pause</button><button id="replay" type="button">Replay</button></div><div id="timeline" class="timeline" role="list" aria-label="Animation stages"></div><p class="disclaimer">Synthetic PCM audio · real CPU executor and plugins · mock/estimated results remain labeled.</p><script>
const sequence=__SEQUENCE__;const events=sequence.events;const points=[[80,190],[270,96],[460,96],[650,190],[840,284],[1040,284]];const stations=document.getElementById('stations'),timeline=document.getElementById('timeline'),token=document.getElementById('token'),tokenLabel=document.getElementById('token-label'),title=document.getElementById('event-title'),detail=document.getElementById('event-detail'),metric=document.getElementById('event-metric'),toggle=document.getElementById('toggle');const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)').matches;let current=0,started=performance.now(),playing=!reduceMotion;const duration=1900;function setPlaybackState(nextPlaying){playing=nextPlaying;toggle.textContent=playing?'Pause':'Play';toggle.setAttribute('aria-label',`${playing?'Pause':'Play'} metric reel animation`);toggle.setAttribute('aria-pressed',String(playing))}points.forEach((point,index)=>{const group=document.createElementNS('http://www.w3.org/2000/svg','g');group.classList.add('station');group.innerHTML=`<circle cx="${point[0]}" cy="${point[1]}" r="30"></circle><text class="index" x="${point[0]}" y="${point[1]+5}">${index+1}</text><text x="${point[0]}" y="${point[1]+57}">${events[index].short}</text>`;stations.appendChild(group)});events.forEach((event,index)=>{const item=document.createElement('button');item.type='button';item.setAttribute('role','listitem');item.innerHTML=`<strong>${String(index+1).padStart(2,'0')} · ${event.status}</strong>${event.title}`;item.addEventListener('click',()=>{current=index;started=performance.now();setPlaybackState(false);render(0)});timeline.appendChild(item)});function render(progress){const next=(current+1)%points.length,from=points[current],to=points[next],x=from[0]+(to[0]-from[0])*progress,y=from[1]+(to[1]-from[1])*progress;token.setAttribute('cx',x);token.setAttribute('cy',y);tokenLabel.setAttribute('x',x);tokenLabel.setAttribute('y',y+4);title.textContent=events[current].title;detail.textContent=events[current].detail;metric.textContent=events[current].metric;document.querySelectorAll('.station').forEach((node,index)=>{node.classList.toggle('active',index===current);node.classList.toggle('done',index<current)});timeline.querySelectorAll('button').forEach((node,index)=>node.setAttribute('aria-current',index===current?'step':'false'))}function animate(now){if(playing){const progress=Math.min(1,(now-started)/duration);render(progress);if(progress>=1){current=(current+1)%events.length;started=now}}else{render(0)}requestAnimationFrame(animate)}toggle.addEventListener('click',()=>{setPlaybackState(!playing);started=performance.now()});document.getElementById('replay').addEventListener('click',()=>{current=0;started=performance.now();setPlaybackState(!reduceMotion)});setPlaybackState(playing);render(0);requestAnimationFrame(animate);
</script></main></body></html>
""".replace("__SEQUENCE__", payload)


def main() -> None:
    manifest = build_manifest()
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    REEL.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    REEL.write_text(render_reel(manifest), encoding="utf-8")
    print(f"wrote {MANIFEST.relative_to(ROOT)}")
    print(f"wrote {REEL.relative_to(ROOT)}")
    print(f"run: {manifest['run']['status']} · {manifest['run']['processed_items']}/{manifest['run']['total_items']} samples")
    print(f"mock WER results: {manifest['evidence']['mock_wer_results']}")


if __name__ == "__main__":
    main()
