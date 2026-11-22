# SpeechEval animation artifacts

Run `python scripts/generate_speecheval_animation.py` from the repository root. It regenerates the deterministic CPU metric manifest and HTML reel using a temporary SQLite database and artifact store.

For the genuine local runtime capture, run `python scripts/generate_real_runtime_video.py`. That path uses the installed Windows System.Speech voice, preserves WAV output, executes the actual worker, and writes an MP4 plus CSV/JSON evidence under `runtime-evidence/`. See [REAL_RUNTIME.md](REAL_RUNTIME.md) for the exact claim boundary. The older HTML reel remains a synthetic fixture reference and must not be treated as captured model output.
