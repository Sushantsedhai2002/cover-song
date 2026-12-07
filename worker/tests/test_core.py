from pathlib import Path

import pytest

from worker.core import WorkerConfig, WorkerError, validate

JOB = "a" * 32
ORIGIN = "https://cover.example"


@pytest.fixture
def config(tmp_path):
    songs = tmp_path / "songs"
    songs.mkdir()
    (songs / "song.wav").write_bytes(b"RIFF")
    (tmp_path / "secret.wav").write_bytes(b"RIFF")
    return WorkerConfig(allowed_origins={ORIGIN}, songs_dir=songs)


def job(**overrides):
    base = {"job_id": JOB, "song_file": "song.wav", "token": "1234567890.abcdefghijklmnopqrstuvwxyz",
            **{f"{k}_url": f"{ORIGIN}/internal/jobs/{JOB}/{k}" for k in ("reference", "progress", "result")}}
    return {**base, **overrides}


def test_valid_input(config):
    assert validate(job(), config)["song"] == (config.songs_dir / "song.wav").resolve()


@pytest.mark.parametrize("overrides", [
    {"job_id": "../../etc"},
    {"song_file": "../secret.wav"},
    {"song_file": "missing.wav"},
    {"song_file": "song.wav; rm -rf /"},
    {"token": "x"},
    {"reference_url": "https://evil.example/internal/jobs/" + JOB + "/reference"},
    {"reference_url": f"{ORIGIN}/internal/jobs/{'b' * 32}/reference"},
    {"result_url": f"{ORIGIN}/internal/jobs/{JOB}/result?x=1"},
    {"result_url": f"https://user:pw@cover.example/internal/jobs/{JOB}/result"},
    {"progress_url": "file:///etc/passwd"},
])
def test_rejects_untrusted_input(config, overrides):
    with pytest.raises(WorkerError):
        validate(job(**overrides), config)


def test_symlink_escape_rejected(config, tmp_path):
    (config.songs_dir / "link.wav").symlink_to(tmp_path / "secret.wav")
    with pytest.raises(WorkerError):
        validate(job(song_file="link.wav"), config)


def test_plain_http_only_for_loopback(tmp_path, config):
    config.allowed_origins = {"http://cover.example", "http://127.0.0.1:8000"}
    with pytest.raises(WorkerError):
        validate(job(**{f"{k}_url": f"http://cover.example/internal/jobs/{JOB}/{k}"
                        for k in ("reference", "progress", "result")}), config)
    validate(job(**{f"{k}_url": f"http://127.0.0.1:8000/internal/jobs/{JOB}/{k}"
                    for k in ("reference", "progress", "result")}), config)
