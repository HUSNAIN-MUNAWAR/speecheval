# SpeechEval CPU metric animation enhancement

## Purpose

Make the artifact-backed evaluation boundary visible: synthetic PCM audio is validated, signal and text metrics run through the real worker executor, explicit `MOCK` and `ESTIMATED` states are preserved, and a frozen manifest artifact carries provenance into later regression comparison.

## Real service boundary

The generator creates two deterministic mono PCM16 WAV samples, then executes the repository's `create_evaluation_job` and `execute_evaluation_job` with the real metric registry, local CPU profile, lifecycle transitions, aggregation, events, and content-addressable artifact storage.

It does not call live TTS or ASR. WER/CER are explicitly mock/manual, pitch is an estimated proxy, and performance is environment-dependent telemetry.

## Reproduce

```bash
python scripts/generate_speecheval_animation.py
```

Outputs:

- `docs/animation/speecheval_metric_sequence.json` — source checksum, model/profile reference, metric statuses, aggregate evidence, and six scene events.
- `apps/web/public/animation/speecheval-metric-reel.html` — dependency-free animated reference reel with pause, replay, and stage selection.
