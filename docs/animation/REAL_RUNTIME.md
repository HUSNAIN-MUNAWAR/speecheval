# Real local runtime evidence

This is the evidence path for the final SpeechEval animation rebuild. It is separate from the older deterministic fixture reel.

Run it on Windows with an installed `Microsoft Zira Desktop` voice:

```bash
python scripts/generate_real_runtime_video.py
```

The script invokes the local `System.Speech.Synthesis.SpeechSynthesizer`, preserves the resulting WAV files, and then runs those files through the repository's real SQL-backed executor and metric registry. It does not create a synthetic tone and it does not inject a transcript.

Outputs:

- `runtime-evidence/audio/*.wav` — captured local voice output;
- `speecheval-real-runtime.mp4` and `speecheval-real-runtime-poster.png` — animation built from the captured run;
- `speecheval-real-runtime-metrics.csv` — per-sample metric rows from the worker;
- `speecheval-real-runtime-summary.json` — claim boundary and aggregate results;
- `speecheval-real-runtime-manifest.json` — the frozen run manifest;
- `speecheval-real-runtime-reproducibility.json` — source/audio hashes and environment caveat.

The local engine is a real installed OS voice, not a repository-trained neural checkpoint. WER/CER are `UNAVAILABLE` because no ASR model or authorized transcript is configured. Pitch is an estimated autocorrelation proxy. Worker timing and manifest timestamps are environment-dependent; the preserved audio hashes and metric rows are the evidence to compare.
