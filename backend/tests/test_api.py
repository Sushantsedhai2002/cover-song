import time

import pytest
from fastapi.testclient import TestClient

from backend import turnstile
from backend.config import ConfigError, Settings, load_settings
from backend.dispatch import COMPLETED, FAILED, RUNNING
from backend.security import verify_worker_token, worker_token

from .conftest import HEADERS, ORIGIN, make_audio


def submit(client, path, song="test_song", headers=HEADERS):
    return client.post(f"/api/jobs?song_id={song}", content=path.read_bytes(), headers=headers)


def other_client(app):
    other = TestClient(app, base_url=ORIGIN)
    other.get("/api/config")
    return other


# ---------------------------------------------------------------- basics and headers

def test_config_sets_http_only_session_cookie(app):
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get("/api/config")
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "cs_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert response.json()["turnstile_site_key"] is None


def test_security_headers(client):
    response = client.get("/api/songs")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"songs": [{"id": "test_song", "title": "Test Song", "artist": "Tester", "guide": None}]}


def test_unknown_host_rejected(client):
    assert client.get("/api/songs", headers={"Host": "evil.example"}).status_code == 400


def test_api_docs_disabled_and_unknown_routes_404(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/api/nope").json() == {"error": "Not found.", "code": "not_found"}


def test_production_requires_secrets():
    with pytest.raises(ConfigError) as error:
        load_settings({"APP_ENV": "production", "PUBLIC_URL": "http://x.example"})
    message = str(error.value)
    assert "SECRET_KEY" in message and "https" in message and "TURNSTILE" in message
    ok = load_settings({"APP_ENV": "production", "PUBLIC_URL": "https://x.example", "SECRET_KEY": "s" * 40,
                        "TURNSTILE_SITE_KEY": "a", "TURNSTILE_SECRET_KEY": "b", "DISPATCH_MODE": "runpod",
                        "RUNPOD_API_KEY": "k", "RUNPOD_ENDPOINT_ID": "e"})
    assert ok.cookie_name == "__Host-cs_session"


# ---------------------------------------------------------------- upload guards

@pytest.mark.parametrize("drop, status", [("X-Cover-Studio", 403), ("X-Voice-Consent", 400)])
def test_upload_requires_app_and_consent_headers(client, voice, drop, status):
    headers = {k: v for k, v in HEADERS.items() if k != drop}
    assert submit(client, voice, headers=headers).status_code == status


def test_cross_site_upload_rejected(client, voice):
    assert submit(client, voice, headers={**HEADERS, "Origin": "https://evil.example"}).status_code == 403
    assert submit(client, voice, headers={**HEADERS, "Sec-Fetch-Site": "cross-site"}).status_code == 403


@pytest.mark.parametrize("song", ["nope", "hidden", "../etc/passwd"])
def test_unknown_or_disabled_song(client, voice, song):
    assert submit(client, voice, song=song).status_code == 404


def test_rejects_short_silent_garbage_and_large(client, tmp_path, settings):
    short = make_audio(tmp_path / "short.wav", 2)
    assert submit(client, short).status_code == 422
    silent = make_audio(tmp_path / "silent.wav", 8, source="anullsrc=r=44100:cl=mono")
    response = submit(client, silent)
    assert response.status_code == 422 and "hear" in response.json()["error"]
    garbage = tmp_path / "garbage.bin"
    garbage.write_bytes(b"#EXTM3U\nhttp://169.254.169.254/\n" * 100)
    assert submit(client, garbage).status_code == 422
    big = tmp_path / "big.bin"
    big.write_bytes(b"\0" * (settings.max_upload_bytes + 1))
    assert submit(client, big).status_code == 413
    assert list((settings.data_dir / "tmp").iterdir()) == []


@pytest.mark.parametrize("name, args", [
    ("voice.webm", ["-c:a", "libopus"]),
    ("voice.m4a", ["-c:a", "aac"]),
    ("voice.mp3", []),
    ("voice.ogg", ["-c:a", "libopus"]),
])
def test_accepts_browser_formats(client, tmp_path, name, args):
    response = submit(client, make_audio(tmp_path / name, 8, codec_args=args))
    assert response.status_code == 202, response.text


def test_turnstile_failure_blocks_upload(client, voice, settings, monkeypatch):
    settings.turnstile_secret_key = "secret"

    async def reject(*_args, **_kwargs):
        return False

    monkeypatch.setattr(turnstile, "verify", reject)
    response = submit(client, voice)
    assert response.status_code == 403


# ---------------------------------------------------------------- quotas and ownership

def test_active_cover_limits(app, client, voice, settings):
    assert submit(client, voice).status_code == 202
    response = submit(client, voice)
    assert response.status_code == 429 and "in progress" in response.json()["error"]
    assert "retry-after" in response.headers
    settings.max_active_per_ip = 2
    assert submit(other_client(app), voice).status_code == 202  # same IP, another person
    assert "network" in submit(other_client(app), voice).json()["error"]


def test_hourly_ip_limit_counts_failed_jobs(app, client, voice, settings):
    settings.max_active_per_session = 10
    store = app.state.store
    for _ in range(settings.ip_hourly_limit):
        job = submit(client, voice).json()
        store.fail(job["id"])
    response = submit(other_client(app), voice)  # same IP, new session
    assert response.status_code == 429 and "hour" in response.json()["error"]


def test_global_daily_budget(app, client, voice, settings):
    settings.global_daily_limit = 1
    job = submit(client, voice).json()
    app.state.store.fail(job["id"])
    assert "today" in submit(client, voice).json()["error"]


def test_jobs_are_private_to_their_session(app, client, voice):
    job = submit(client, voice).json()
    assert job["status"] == "queued" and job["queue_position"] == 1
    other = other_client(app)
    assert other.get(f"/api/jobs/{job['id']}").status_code == 404
    assert other.get("/api/jobs").json() == {"jobs": []}
    assert other.delete(f"/api/jobs/{job['id']}", headers=HEADERS).status_code == 404
    assert client.get(f"/api/jobs/{job['id']}").json()["id"] == job["id"]
    assert [j["id"] for j in client.get("/api/jobs").json()["jobs"]] == [job["id"]]


# ---------------------------------------------------------------- lifecycle with the worker

def dispatch_one(app, client, dispatcher, voice):
    job = submit(client, voice).json()
    app.state.scheduler.tick()
    job_id, payload = dispatcher.submitted[-1]
    assert job_id == job["id"]
    return job_id, payload, {"Authorization": f"Bearer {payload['token']}"}


def test_full_lifecycle(app, client, dispatcher, voice, tmp_path, settings):
    job_id, payload, auth = dispatch_one(app, client, dispatcher, voice)
    assert payload["song_file"] == "test_song.wav"
    assert payload["result_url"] == f"{ORIGIN}/internal/jobs/{job_id}/result"
    assert "voice" not in str(payload)
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "dispatched"

    # Worker endpoints need the job's own token.
    assert client.get(f"/internal/jobs/{job_id}/reference").status_code == 401
    wrong = worker_token(settings.secret_key, "0" * 32, 60)
    assert client.get(f"/internal/jobs/{job_id}/reference",
                      headers={"Authorization": f"Bearer {wrong}"}).status_code == 401
    reference = client.get(f"/internal/jobs/{job_id}/reference", headers=auth)
    assert reference.status_code == 200 and reference.content[:4] == b"RIFF"

    assert client.post(f"/internal/jobs/{job_id}/progress", json={"stage": "converting"}, headers=auth).status_code == 204
    assert client.post(f"/internal/jobs/{job_id}/progress", json={"stage": "<script>"}, headers=auth).status_code == 400
    status = client.get(f"/api/jobs/{job_id}").json()
    assert status["status"] == "processing" and status["stage"] == "converting"

    # Only a real MP3 is accepted as the result.
    html = b"<html><script>alert(1)</script></html>"
    assert client.put(f"/internal/jobs/{job_id}/result", content=html, headers=auth).status_code == 422
    mp3 = make_audio(tmp_path / "out.mp3", 3)
    assert client.put(f"/internal/jobs/{job_id}/result", content=mp3.read_bytes(), headers=auth).status_code == 204
    assert client.put(f"/internal/jobs/{job_id}/result", content=mp3.read_bytes(), headers=auth).status_code == 409

    done = client.get(f"/api/jobs/{job_id}").json()
    assert done["status"] == "completed" and done["audio_url"] == f"/api/jobs/{job_id}/audio"
    assert not (settings.data_dir / "jobs" / job_id / "reference.wav").exists()  # voice data deleted

    audio = client.get(done["audio_url"], headers={"Range": "bytes=0-99"})
    assert audio.status_code == 206 and len(audio.content) == 100
    assert audio.headers["content-type"] == "audio/mpeg"
    assert "sandbox" in audio.headers["content-security-policy"]
    assert other_client(app).get(done["audio_url"]).status_code == 404

    dispatcher.states[f"remote-{job_id}"] = COMPLETED
    app.state.scheduler.tick()
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "completed"


def test_remote_failure_marks_job_failed(app, client, dispatcher, voice, settings):
    job_id, _payload, _auth = dispatch_one(app, client, dispatcher, voice)
    dispatcher.states[f"remote-{job_id}"] = RUNNING
    app.state.scheduler.tick()
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "processing"
    dispatcher.states[f"remote-{job_id}"] = FAILED
    app.state.scheduler.tick()
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "failed" and "try again" in job["error"]
    assert not (settings.data_dir / "jobs" / job_id / "reference.wav").exists()


def test_completed_without_upload_is_failure(app, client, dispatcher, voice):
    job_id, _payload, _auth = dispatch_one(app, client, dispatcher, voice)
    dispatcher.states[f"remote-{job_id}"] = COMPLETED
    app.state.scheduler.tick()
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "failed"


def test_concurrency_cap_and_timeout(app, dispatcher, voice, settings):
    settings.max_concurrent_jobs = 1
    clients = [other_client(app) for _ in range(2)]
    settings.ip_hourly_limit = settings.ip_daily_limit = 10
    ids = [submit(c, voice).json()["id"] for c in clients]
    app.state.scheduler.tick()
    assert [j for j, _ in dispatcher.submitted] == ids[:1]
    assert clients[1].get(f"/api/jobs/{ids[1]}").json()["queue_position"] == 1

    app.state.scheduler.tick(now=time.time() + settings.job_timeout_seconds + settings.queue_ttl_seconds + 1)
    assert clients[0].get(f"/api/jobs/{ids[0]}").json()["status"] == "failed"
    assert dispatcher.cancelled == [f"remote-{ids[0]}"]


def test_dispatch_errors_retry_then_fail(app, client, dispatcher, voice):
    dispatcher.fail_submit = True
    job = submit(client, voice).json()
    for _ in range(4):
        app.state.scheduler.tick()
        assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"
    app.state.scheduler.tick()
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "failed"


def test_delete_cancels_and_removes_files(app, client, dispatcher, voice, settings):
    job_id, _payload, auth = dispatch_one(app, client, dispatcher, voice)
    assert client.delete(f"/api/jobs/{job_id}").status_code == 403  # needs the app header
    assert client.delete(f"/api/jobs/{job_id}", headers=HEADERS).status_code == 204
    assert dispatcher.cancelled == [f"remote-{job_id}"]
    assert not (settings.data_dir / "jobs" / job_id).exists()
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert client.get(f"/internal/jobs/{job_id}/reference", headers=auth).status_code == 409


def test_results_expire(app, client, dispatcher, voice, tmp_path, settings):
    job_id, _payload, auth = dispatch_one(app, client, dispatcher, voice)
    mp3 = make_audio(tmp_path / "out.mp3", 3)
    client.put(f"/internal/jobs/{job_id}/result", content=mp3.read_bytes(), headers=auth)
    app.state.scheduler.cleanup(time.time() + settings.result_retention_hours * 3600 + 1)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "expired" and job["audio_url"] is None
    assert not (settings.data_dir / "jobs" / job_id).exists()


def test_worker_token_expiry():
    token = worker_token("k" * 40, "a" * 32, 60, now=1000)
    assert verify_worker_token("k" * 40, "a" * 32, token, now=1059)
    assert not verify_worker_token("k" * 40, "a" * 32, token, now=1061)
    assert not verify_worker_token("k" * 40, "b" * 32, token, now=1000)
    assert not verify_worker_token("other" * 10, "a" * 32, token, now=1000)


def test_flood_limit(app, settings):
    settings_limit = 5
    app2_settings = Settings(**{**settings.__dict__, "api_requests_per_minute": settings_limit,
                                "data_dir": settings.data_dir.parent / "data2",
                                "database_url": f"sqlite:///{settings.data_dir.parent / 'flood.db'}"})
    from backend.main import create_app
    from .conftest import FakeDispatcher
    with TestClient(create_app(app2_settings, FakeDispatcher(), start_scheduler=False), base_url=ORIGIN) as c:
        codes = [c.get("/api/songs").status_code for _ in range(settings_limit + 1)]
    assert codes[-1] == 429 and codes[:-1] == [200] * settings_limit
