import os

import pytest

from app.artifacts.storage import ArtifactPathError, LocalArtifactStorage


def test_artifact_storage_rejects_empty_key(tmp_path):
    storage = LocalArtifactStorage(tmp_path / "artifacts")
    with pytest.raises(ArtifactPathError):
        storage.write_bytes("", b"audio")


def test_artifact_storage_writes_complete_private_artifact(tmp_path):
    storage = LocalArtifactStorage(tmp_path / "artifacts")
    stored = storage.write_bytes("runs/one/sample.wav", b"audio-bytes", "audio/wav")
    path = storage.resolve(stored.storage_key)
    assert path.read_bytes() == b"audio-bytes"
    assert path.stat().st_size == stored.size_bytes
    if os.name != "nt":
        assert oct(path.stat().st_mode & 0o777) == "0o600"
