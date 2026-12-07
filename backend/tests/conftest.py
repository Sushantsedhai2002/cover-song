import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.dispatch import QUEUED
from backend.main import create_app

ORIGIN = "http://localhost"
HEADERS = {"X-Cover-Studio": "1", "X-Voice-Consent": "own-voice", "Origin": ORIGIN}


def make_audio(path: Path, seconds: float, *, codec_args=(), source="sine=frequency=220:sample_rate=44100") -> Path:
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", source,
                    "-t", str(seconds), *codec_args, str(path)], check=True)
    return path


class FakeDispatcher:
    def __init__(self):
        self.submitted = []
        self.cancelled = []
        self.states = {}
        self.fail_submit = False

    def submit(self, job_id, payload):
        from backend.dispatch import DispatchError
        if self.fail_submit:
            raise DispatchError("down")
        remote = f"remote-{job_id}"
        self.submitted.append((job_id, payload))
        self.states[remote] = QUEUED
        return remote

    def status(self, remote_id):
        return self.states.get(remote_id, "unknown")

    def cancel(self, remote_id):
        self.cancelled.append(remote_id)

    def close(self):
        pass


@pytest.fixture
def settings(tmp_path):
    songs = tmp_path / "songs.json"
    songs.write_text(json.dumps({"songs": [
        {"id": "test_song", "title": "Test Song", "artist": "Tester", "file": "test_song.wav"},
        {"id": "hidden", "title": "Hidden", "file": "hidden.wav", "enabled": False},
    ]}))
    return Settings(
        public_url=ORIGIN, secret_key="x" * 48, data_dir=tmp_path / "data",
        database_url=f"sqlite:///{tmp_path / 'test.db'}", catalog_path=songs, cookie_secure=False,
        dispatch_mode="local", max_concurrent_jobs=2,
    )


@pytest.fixture
def dispatcher():
    return FakeDispatcher()


@pytest.fixture
def app(settings, dispatcher):
    return create_app(settings, dispatcher=dispatcher, start_scheduler=False)


@pytest.fixture
def client(app):
    with TestClient(app, base_url=ORIGIN) as test_client:
        test_client.get("/api/config")  # receive a session cookie
        yield test_client


@pytest.fixture
def voice(tmp_path):
    return make_audio(tmp_path / "voice.wav", 8)
