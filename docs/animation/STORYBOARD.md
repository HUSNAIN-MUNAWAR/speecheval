# Storyboard: SpeechEval evidence loop

1. **Fixture** — stage two authorized synthetic PCM samples and a content hash.
2. **Validate** — decode the WAV signal and check format, duration, and corruption boundaries.
3. **Signal** — compute duration, silence, clipping, loudness, and estimated pitch/prosody metrics.
4. **Text** — compute normalization and speech rate; retain mock/manual WER/CER labels.
5. **Aggregate** — persist per-sample results, means, lifecycle events, and a v2 manifest artifact.
6. **Boundary** — preserve metric versions, dataset/model/profile provenance, and limitations before regression comparison.

The reel communicates reproducibility and evidence provenance, not a universal speech-quality score.
