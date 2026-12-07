"""Real HTTP server + LocalDispatcher + worker subprocess, with a stand-in for cover.py."""
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from backend.main import create_app

from .conftest import HEADERS, make_audio

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_cover_end_to_end(settings, tmp_path, monkeypatch):
    port = free_port()
    songs = tmp_path / "worker-songs"
    songs.mkdir()
    make_audio(songs / "test_song.wav", 5)
    monkeypatch.setenv("WORKER_SONGS_DIR", str(songs))
    settings.public_url = f"http://127.0.0.1:{port}"
    settings.local_worker_python = sys.executable
    settings.local_cover_script = str(ROOT / "worker" / "tests" / "fake_cover.py")
    settings.poll_interval_seconds = 0.2
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        base = settings.public_url
        with httpx.Client(base_url=base, timeout=30) as client:
            for _ in range(100):
                try:
                    client.get("/healthz")
                    break
                except httpx.ConnectError:
                    time.sleep(0.05)
            client.get("/api/config")
            voice = make_audio(tmp_path / "voice.webm", 8, codec_args=["-c:a", "libopus"])
            created = client.post("/api/jobs?song_id=test_song", content=voice.read_bytes(),
                                  headers={**HEADERS, "Origin": base})
            assert created.status_code == 202, created.text
            job_id = created.json()["id"]
            deadline = time.time() + 60
            while time.time() < deadline:
                job = client.get(f"/api/jobs/{job_id}").json()
                if job["status"] in ("completed", "failed"):
                    break
                time.sleep(0.2)
            log = (settings.data_dir / "jobs" / job_id / "worker.log")
            assert job["status"] == "completed", log.read_text() if log.exists() else job
            audio = client.get(job["audio_url"])
            assert audio.status_code == 200 and len(audio.content) > 1000
            assert "done in" in log.read_text()
    finally:
        server.should_exit = True
        thread.join(timeout=20)
