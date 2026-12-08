"""Launch features: singing check, sing-along guides and lyrics, translatable errors, wait estimates,
and share videos."""

import json
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import voicecheck
from backend.catalog import LyricLine, load_catalog, parse_lrc
from backend.config import Settings
from backend.main import create_app
from backend.sharevideo import build_ass

from .conftest import HEADERS, ORIGIN, make_audio


def write_wav(path: Path, samples: np.ndarray, rate: int = 44100) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((np.clip(samples, -1, 1) * 30000).astype("<i2").tobytes())
    return path


def speech_like(path: Path, seconds=8.0, rate=44100) -> Path:
    """Syllables of ~0.3-0.6 s whose pitch keeps gliding, with pauses: how talking measures."""
    rng = np.random.default_rng(1)
    out, t = [], 0.0
    while t < seconds:
        length = rng.uniform(0.3, 0.6)
        n = int(length * rate)
        start, end = rng.uniform(100, 200), rng.uniform(100, 200)
        f = np.linspace(start, end, n) * (1 + 0.06 * np.sin(np.linspace(0, 6 * np.pi, n)))
        phase = 2 * np.pi * np.cumsum(f) / rate
        tone = 0.5 * (np.sin(phase) + 0.5 * np.sin(2 * phase) + 0.25 * np.sin(3 * phase)) * np.hanning(n)
        gap = np.zeros(int(rng.uniform(0.08, 0.2) * rate))
        out += [tone, gap]
        t += length + len(gap) / rate
    return write_wav(path, np.concatenate(out))


def sung(path: Path, rate=44100) -> Path:
    """Held notes of about a second with gentle vibrato."""
    notes = []
    for hz in (196, 220, 247, 220, 196, 175, 196, 220):
        n = int(0.95 * rate)
        f = hz * (1 + 0.01 * np.sin(2 * np.pi * 5.5 * np.arange(n) / rate))
        phase = 2 * np.pi * np.cumsum(f) / rate
        notes += [0.5 * (np.sin(phase) + 0.4 * np.sin(2 * phase)) * np.hanning(n) ** 0.3, np.zeros(int(0.08 * rate))]
    return write_wav(path, np.concatenate(notes))


# ---------------------------------------------------------------- singing check

def test_singing_passes_and_speech_is_flagged(tmp_path):
    singing = voicecheck.singing_stats(sung(tmp_path / "sung.wav"))
    assert not singing.looks_like_speech and not singing.too_little_voice
    assert 180 < singing.median_f0 < 230
    talking = voicecheck.singing_stats(speech_like(tmp_path / "talk.wav"))
    assert talking.looks_like_speech, talking


def test_noise_has_too_little_voice(tmp_path):
    noise = make_audio(tmp_path / "noise.wav", 8, source="anoisesrc=d=8:a=0.3:r=44100")
    assert voicecheck.singing_stats(noise).too_little_voice


@pytest.fixture
def client(app):
    with TestClient(app, base_url=ORIGIN) as test_client:
        test_client.get("/api/config")
        yield test_client


def submit(client, path, song="test_song"):
    return client.post(f"/api/jobs?song_id={song}", content=path.read_bytes(), headers=HEADERS)


def test_speech_and_noise_rejected_before_queueing(client, tmp_path, settings):
    talk = submit(client, speech_like(tmp_path / "talk.wav"))
    assert talk.status_code == 422 and talk.json()["code"] == "sounds_like_speech"
    noise = submit(client, make_audio(tmp_path / "noise.wav", 8, source="anoisesrc=d=8:a=0.3:r=44100"))
    assert noise.status_code == 422 and noise.json()["code"] == "no_singing"
    assert client.get("/api/jobs").json()["jobs"] == []
    assert submit(client, sung(tmp_path / "sung.wav")).status_code == 202


def test_errors_carry_codes_and_params(client, tmp_path):
    short = submit(client, make_audio(tmp_path / "short.wav", 2))
    body = short.json()
    assert body["code"] == "too_short" and body["params"]["min"] == 5 and body["error"]
    assert client.post("/api/jobs?song_id=nope", content=b"x", headers=HEADERS).json()["code"] == "unknown_song"
    first = submit(client, make_audio(tmp_path / "v.wav", 8))
    assert first.status_code == 202
    busy = submit(client, make_audio(tmp_path / "v2.wav", 8))
    assert busy.status_code == 429 and busy.json()["code"] == "active_session"


# ---------------------------------------------------------------- guides and lyrics

def test_parse_lrc_and_window():
    lines = parse_lrc("[ar:Someone]\n[00:10.00]first line\n[00:14.50]  second   line \n[01:02.3]third\nnot a line\n")
    assert lines == (LyricLine(10.0, "first line"), LyricLine(14.5, "second line"), LyricLine(62.3, "third"))
    from backend.catalog import Song
    song = Song(id="s", title="S", artist="", file="s.wav", lyrics=lines)
    # A line already showing at the window start is kept, from 0.
    assert song.lines_between(12.0, 20.0) == [LyricLine(0.0, "first line"), LyricLine(2.5, "second line")]
    assert song.lines_between(70.0, 80.0) == [LyricLine(0.0, "third")]


@pytest.fixture
def guided_settings(settings):
    root = settings.catalog_path.parent
    (root / "guides").mkdir()
    for kind in ("vocal", "karaoke"):
        make_audio(root / "guides" / f"test_song-{kind}.mp3", 4)
    (root / "guides" / "test_song.json").write_text(json.dumps({"start": 30.0, "seconds": 15.0}))
    (root / "lyrics").mkdir()
    (root / "lyrics" / "test_song.lrc").write_text("[00:28.00]before\n[00:33.00]inside\n[00:50.00]after\n")
    return settings


def test_guides_are_listed_and_served(guided_settings, dispatcher):
    app = create_app(guided_settings, dispatcher=dispatcher, start_scheduler=False)
    with TestClient(app, base_url=ORIGIN) as client:
        song = client.get("/api/songs").json()["songs"][0]
        assert song["guide"] == {"start": 30.0, "seconds": 15.0,
                                 "lines": [{"t": 0.0, "text": "before"}, {"t": 3.0, "text": "inside"}]}
        clip = client.get("/api/songs/test_song/guide/karaoke")
        assert clip.status_code == 200 and clip.headers["content-type"] == "audio/mpeg"
        assert "max-age" in clip.headers["cache-control"]
        assert client.get("/api/songs/test_song/guide/other").status_code == 404
        assert client.get("/api/songs/test_song/guide/..%2Fsongs.json").status_code == 404
        assert client.get("/api/songs/hidden/guide/vocal").status_code == 404


def test_guide_needs_both_clips(settings):
    root = settings.catalog_path.parent
    (root / "guides").mkdir()
    make_audio(root / "guides" / "test_song-vocal.mp3", 2)
    (root / "guides" / "test_song.json").write_text(json.dumps({"start": 1, "seconds": 2}))
    assert load_catalog(settings.catalog_path)["test_song"].guide is None


# ---------------------------------------------------------------- wait estimate and download size

def complete_one(app, client, dispatcher, tmp_path, seconds=40):
    job = submit(client, make_audio(tmp_path / "voice.wav", 8)).json()
    app.state.scheduler.tick()
    _job_id, payload = dispatcher.submitted[-1]
    auth = {"Authorization": f"Bearer {payload['token']}"}
    mp3 = make_audio(tmp_path / "out.mp3", seconds)
    assert client.put(f"/internal/jobs/{job['id']}/result", content=mp3.read_bytes(), headers=auth).status_code == 204
    return job["id"]


def test_queue_eta_and_audio_size(app, client, dispatcher, tmp_path):
    queued = submit(client, make_audio(tmp_path / "voice.wav", 8)).json()
    assert queued["status"] == "queued" and queued["queue_position"] == 1
    assert queued["eta_seconds"] > 0
    app.state.scheduler.tick()
    running = client.get(f"/api/jobs/{queued['id']}").json()
    assert running["status"] == "dispatched" and running["eta_seconds"] >= 20
    _job_id, payload = dispatcher.submitted[-1]
    mp3 = make_audio(tmp_path / "out.mp3", 3)
    client.put(f"/internal/jobs/{queued['id']}/result", content=mp3.read_bytes(),
               headers={"Authorization": f"Bearer {payload['token']}"})
    done = client.get(f"/api/jobs/{queued['id']}").json()
    assert done["eta_seconds"] is None and done["audio_bytes"] == mp3.stat().st_size


# ---------------------------------------------------------------- share videos

def test_share_video_lifecycle(app, client, dispatcher, tmp_path, settings):
    job_id = complete_one(app, client, dispatcher, tmp_path)
    url = f"/api/jobs/{job_id}/video"
    assert client.post(url, json={"start": 0, "seconds": 15}).status_code == 403  # no app header
    assert client.post(url, json={"start": 0, "seconds": 17}, headers=HEADERS).status_code == 400
    assert client.post(url, json={"start": 0, "seconds": 15, "lang": "fr"}, headers=HEADERS).status_code == 400

    made = client.post(url, json={"start": 999, "seconds": 30, "lang": "ne"}, headers=HEADERS)
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["seconds"] == 30 and body["start"] == pytest.approx(10, abs=0.2)  # clamped to the end
    video = client.get(body["video_url"])
    assert video.status_code == 200 and video.headers["content-type"] == "video/mp4"
    assert "sandbox" in video.headers["content-security-policy"]
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height",
                            "-of", "json", "-"], input=video.content, capture_output=True, check=True)
    streams = {s["codec_name"]: s for s in json.loads(probe.stdout)["streams"]}
    assert streams["h264"]["width"] == 720 and streams["h264"]["height"] == 1280 and "aac" in streams
    download = client.get(f"{url}?download=1")
    assert download.headers["content-disposition"].startswith("attachment")
    assert TestClient(app, base_url=ORIGIN).get(url).status_code == 404  # another browser

    # Only one video is kept per cover, and it goes when the cover is deleted.
    assert client.post(url, json={"start": 0, "seconds": 15}, headers=HEADERS).status_code == 200
    assert len(list((settings.data_dir / "jobs" / job_id).glob("*.mp4"))) == 1
    assert client.delete(f"/api/jobs/{job_id}", headers=HEADERS).status_code == 204
    assert not (settings.data_dir / "jobs" / job_id).exists()


def test_share_video_needs_a_finished_cover_and_is_rate_limited(app, client, dispatcher, tmp_path, settings):
    pending = submit(client, make_audio(tmp_path / "voice.wav", 8)).json()
    response = client.post(f"/api/jobs/{pending['id']}/video", json={"start": 0, "seconds": 15}, headers=HEADERS)
    assert response.status_code == 404 and response.json()["code"] == "not_available"
    client.delete(f"/api/jobs/{pending['id']}", headers=HEADERS)

    job_id = complete_one(app, client, dispatcher, tmp_path, seconds=20)
    for _ in range(settings.share_videos_per_hour):
        assert client.post(f"/api/jobs/{job_id}/video", json={"start": 0, "seconds": 15},
                           headers=HEADERS).status_code == 200
    limited = client.post(f"/api/jobs/{job_id}/video", json={"start": 0, "seconds": 15}, headers=HEADERS)
    assert limited.status_code == 429 and limited.json()["code"] == "video_limit"


def test_ass_text_cannot_inject_overrides():
    ass = build_ass(title="Evil {\\pos(0,0)} title\\N", artist="A", site="example.com", lang="ne", seconds=15,
                    lines=[LyricLine(0, "{\\an7}line")])
    events = [line for line in ass.splitlines() if line.startswith("Dialogue")]
    assert not any("{\\pos" in e or "{\\an7" in e or "\\N" in e for e in events)
    assert any("मूल गायक: A" in e for e in events) and any("example.com" in e for e in events)


def test_share_site_label(settings):
    assert Settings(public_url="https://www.covers.example").share_site == "covers.example"
    assert Settings(public_url="https://x.example", share_site_label="Cover Studio").share_site == "Cover Studio"
