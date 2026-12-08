"""Cover Studio API.

Public (browser) routes live under /api, GPU worker callbacks under /internal.
Run: backend/.venv/bin/uvicorn backend.main:app --port 8000
"""

from __future__ import annotations

import logging
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import sharevideo, turnstile
from .audio import AudioError, decode_reference, probe_mp3
from .catalog import GUIDE_KINDS, guide_path, load_catalog
from .config import Settings, load_settings
from .db import make_session_factory
from .dispatch import Dispatcher, make_dispatcher
from .jobs import STAGES, JobStore, QuotaError, Scheduler
from .security import (JOB_ID, SESSION_TOKEN, SecurityHeadersMiddleware, SlidingWindowLimiter, client_ip,
                       keyed_hash, require_same_origin, verify_worker_token)

log = logging.getLogger("cover.api")
CHUNK = 64 * 1024


class BodyTooLarge(Exception):
    pass


def user_error(status: int, code: str, message: str, headers: dict | None = None, **params) -> HTTPException:
    """An error the browser shows. `code` (plus params) lets it translate; `error` is the English text."""
    detail = {"error": message, "code": code}
    if params:
        detail["params"] = params
    return HTTPException(status, detail, headers=headers)


def quota_error(error: QuotaError) -> HTTPException:
    return user_error(429, error.code, str(error), headers={"Retry-After": str(error.retry_after)})


class VideoRequest(BaseModel):
    start: float
    seconds: int
    lang: str = "en"


async def save_body(request: Request, target: Path, limit: int) -> int:
    declared = request.headers.get("content-length")
    if declared is not None:
        if not re.fullmatch(r"\d{1,12}", declared):
            raise user_error(400, "bad_request", "Invalid Content-Length.")
        if int(declared) > limit:
            raise BodyTooLarge
    size = 0
    with target.open("xb") as stream:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise BodyTooLarge
            stream.write(chunk)
    return size


def create_app(settings: Settings | None = None, dispatcher: Dispatcher | None = None,
               start_scheduler: bool = True) -> FastAPI:
    settings = settings or load_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    songs = load_catalog(settings.catalog_path)
    store = JobStore(settings, make_session_factory(settings.database_url), songs)
    scheduler = Scheduler(store, dispatcher or make_dispatcher(settings))
    api_limiter = SlidingWindowLimiter(settings.api_requests_per_minute, 60)
    upload_limiter = SlidingWindowLimiter(settings.upload_attempts_per_10min, 600)
    video_limiter = SlidingWindowLimiter(settings.share_videos_per_hour, 3600)
    decode_slots = anyio.Semaphore(4)
    # Videos render on this server's CPU: one at a time, and only a short line may wait.
    video_slots = anyio.Semaphore(1)
    video_waiting = {"count": 0}

    @asynccontextmanager
    async def lifespan(_app):
        if start_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            if start_scheduler:
                scheduler.stop()

    app = FastAPI(title="Cover Studio", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.store, app.state.scheduler = settings, store, scheduler
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)

    # ------------------------------------------------------------------ errors
    @app.exception_handler(HTTPException)
    async def http_error(_request, error: HTTPException):
        body = error.detail if isinstance(error.detail, dict) else {"error": error.detail}
        return JSONResponse(body, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _error):
        return JSONResponse({"error": "Invalid request.", "code": "bad_request"}, status_code=400)

    @app.exception_handler(Exception)
    async def server_error(_request, error: Exception):
        log.exception("unhandled error", exc_info=error)
        return JSONResponse({"error": "Something went wrong on our side. Please try again.", "code": "server_error"},
                            status_code=500)

    # ------------------------------------------------------------------ dependencies
    def ip_key(request: Request) -> str:
        return keyed_hash(settings.secret_key, "ip", client_ip(request, settings))

    def rate_limited(request: Request) -> None:
        if not api_limiter.allow(client_ip(request, settings)):
            raise user_error(429, "rate_limited", "Too many requests. Slow down a little.", headers={"Retry-After": "60"})

    def session_key(request: Request, response: Response) -> str:
        token = request.cookies.get(settings.cookie_name, "")
        if not SESSION_TOKEN.fullmatch(token):
            token = secrets.token_urlsafe(32)
            response.set_cookie(settings.cookie_name, token, max_age=180 * 24 * 3600, path="/",
                                secure=settings.cookie_secure, httponly=True, samesite="lax")
        return keyed_hash(settings.secret_key, "session", token)

    def existing_session_key(request: Request) -> str | None:
        token = request.cookies.get(settings.cookie_name, "")
        return keyed_hash(settings.secret_key, "session", token) if SESSION_TOKEN.fullmatch(token) else None

    def owned_job(job_id: str, request: Request):
        key = existing_session_key(request)
        job = store.get_owned(job_id, key) if key and JOB_ID.fullmatch(job_id) else None
        if job is None:
            raise user_error(404, "not_found", "Cover not found.")
        return job

    def worker_job(job_id: str, request: Request):
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
        if not JOB_ID.fullmatch(job_id) or not verify_worker_token(settings.secret_key, job_id, token):
            raise HTTPException(401, "Invalid worker token.")
        job = store.get(job_id)
        if job is None or job.status not in ("dispatched", "processing"):
            raise HTTPException(409, "This job is not running.")
        return job

    # ------------------------------------------------------------------ public API
    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.get("/api/config", dependencies=[Depends(rate_limited)])
    def config(_session: str = Depends(session_key)):
        return {
            "turnstile_site_key": settings.turnstile_site_key or None,
            "turnstile_action": turnstile.ACTION,
            "max_upload_bytes": settings.max_upload_bytes,
            "min_reference_seconds": settings.min_reference_seconds,
            "max_reference_seconds": settings.max_reference_seconds,
            "result_retention_hours": settings.result_retention_hours,
            "share_lengths": list(sharevideo.LENGTHS),
        }

    @app.get("/api/songs", dependencies=[Depends(rate_limited)])
    def list_songs():
        return {"songs": [song.public() for song in songs.values()]}

    @app.get("/api/songs/{song_id}/guide/{kind}", dependencies=[Depends(rate_limited)])
    def song_guide(song_id: str, kind: str):
        song = songs.get(song_id)
        if song is None or song.guide is None or kind not in GUIDE_KINDS:
            raise user_error(404, "not_found", "Not found.")
        return FileResponse(guide_path(settings.catalog_path.parent, song.id, kind), media_type="audio/mpeg",
                            headers={"Cache-Control": "public, max-age=86400",
                                     "Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.get("/api/jobs", dependencies=[Depends(rate_limited)])
    def list_jobs(session: str = Depends(session_key)):
        return {"jobs": store.list_owned(session)}

    @app.post("/api/jobs", status_code=202, dependencies=[Depends(rate_limited)])
    async def create_job(request: Request, song_id: str = "", session: str = Depends(session_key),
                         ip: str = Depends(ip_key)):
        require_same_origin(request, settings)
        if request.headers.get("x-voice-consent") != "own-voice":
            raise user_error(400, "consent_required", "Please confirm this is your own voice.")
        song = songs.get(song_id)
        if song is None:
            raise user_error(404, "unknown_song", "Choose a song from the list.")
        if not upload_limiter.allow(ip):
            raise user_error(429, "too_many_attempts", "Too many attempts. Please wait a few minutes.",
                             headers={"Retry-After": "600"})
        try:
            await run_in_threadpool(store.check_quota, session, ip)
        except QuotaError as error:
            raise quota_error(error) from error
        if not await turnstile.verify(settings, request.headers.get("x-turnstile-token"), client_ip(request, settings)):
            raise user_error(403, "turnstile_failed",
                             "We couldn't verify you're human. Please complete the check and try again.")

        tmp = settings.data_dir / "tmp"
        upload = tmp / f"{uuid.uuid4().hex}.upload"
        decoded = tmp / f"{uuid.uuid4().hex}.wav"
        try:
            try:
                await save_body(request, upload, settings.max_upload_bytes)
            except BodyTooLarge as error:
                mib = settings.max_upload_bytes // (1024 * 1024)
                raise user_error(413, "too_large", f"Recordings must be smaller than {mib} MB.", mb=mib) from error
            if upload.stat().st_size == 0:
                raise user_error(400, "empty_recording", "The recording is empty.")
            async with decode_slots:
                info = await run_in_threadpool(
                    decode_reference, upload, decoded,
                    min_seconds=settings.min_reference_seconds, max_seconds=settings.max_reference_seconds)
            return await run_in_threadpool(store.create, session_key=session, ip_key=ip, song=song,
                                           reference=decoded, seconds=info.seconds)
        except AudioError as error:
            raise user_error(422, error.code, str(error), **error.params) from error
        except QuotaError as error:
            raise quota_error(error) from error
        finally:
            upload.unlink(missing_ok=True)
            decoded.unlink(missing_ok=True)

    @app.get("/api/jobs/{job_id}", dependencies=[Depends(rate_limited)])
    def get_job(job=Depends(owned_job)):
        return store.public(job)

    @app.get("/api/jobs/{job_id}/audio", dependencies=[Depends(rate_limited)])
    def get_audio(download: bool = False, job=Depends(owned_job)):
        path = store.result_path(job.id)
        if job.status != "completed" or not path.is_file():
            raise user_error(404, "not_available", "This cover is not available.")
        song = songs.get(job.song_id)
        name = f"{song.id if song else 'cover'}-my-cover.mp3"
        return FileResponse(path, media_type="audio/mpeg", filename=name,
                            content_disposition_type="attachment" if download else "inline",
                            headers={"Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.post("/api/jobs/{job_id}/video", dependencies=[Depends(rate_limited)])
    async def make_video(request: Request, body: VideoRequest, job=Depends(owned_job),
                         session: str = Depends(session_key)):
        require_same_origin(request, settings)
        if body.seconds not in sharevideo.LENGTHS or body.lang not in sharevideo.LABELS:
            raise user_error(400, "bad_request", "Invalid request.")
        cover = store.result_path(job.id)
        if job.status != "completed" or not cover.is_file():
            raise user_error(404, "not_available", "This cover is not available.")
        if not video_limiter.allow(session):
            raise user_error(429, "video_limit", "You've made a lot of videos this hour. Please try again later.",
                             headers={"Retry-After": "900"})
        if video_waiting["count"] >= settings.max_waiting_videos:
            raise user_error(503, "video_busy", "Lots of people are making videos right now. Try again in a minute.",
                             headers={"Retry-After": "60"})
        song = songs.get(job.song_id)
        video_waiting["count"] += 1
        try:
            async with video_slots:
                duration = await run_in_threadpool(sharevideo.audio_duration, cover)
                seconds = min(body.seconds, int(duration))
                if seconds < 5:
                    raise user_error(422, "video_failed", "We couldn't make a video of this cover.")
                start = round(min(max(0.0, body.start), duration - seconds), 2)
                lines = song.lines_between(start, start + seconds) if song else []
                partial = store.dir(job.id) / f"share-{uuid.uuid4().hex}.mp4"
                try:
                    await run_in_threadpool(
                        sharevideo.render, cover, partial,
                        request=sharevideo.ShareRequest(start=start, seconds=seconds, lang=body.lang),
                        title=song.title if song else "My cover", artist=song.artist if song else "",
                        site=settings.share_site, lines=lines, work_dir=store.dir(job.id))
                    partial.replace(store.video_path(job.id))
                except sharevideo.VideoError as error:
                    log.warning("video for %s failed: %s", job.id, error)
                    raise user_error(500, "video_failed", "We couldn't make a video of this cover.") from error
                finally:
                    partial.unlink(missing_ok=True)
        finally:
            video_waiting["count"] -= 1
        path = store.video_path(job.id)
        return {"video_url": f"/api/jobs/{job.id}/video?v={int(path.stat().st_mtime * 1000)}",
                "bytes": path.stat().st_size, "start": start, "seconds": seconds}

    @app.get("/api/jobs/{job_id}/video", dependencies=[Depends(rate_limited)])
    def get_video(download: bool = False, job=Depends(owned_job)):
        path = store.video_path(job.id)
        if job.status != "completed" or not path.is_file():
            raise user_error(404, "not_available", "This video is not available.")
        song = songs.get(job.song_id)
        return FileResponse(path, media_type="video/mp4", filename=f"{song.id if song else 'cover'}-my-cover.mp4",
                            content_disposition_type="attachment" if download else "inline",
                            headers={"Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.delete("/api/jobs/{job_id}", status_code=204, dependencies=[Depends(rate_limited)])
    def delete_job(request: Request, job=Depends(owned_job)):
        require_same_origin(request, settings)
        remote = store.delete(job.id)
        if remote:
            scheduler.dispatcher.cancel(remote)
        return Response(status_code=204)

    # ------------------------------------------------------------------ GPU worker callbacks
    @app.get("/internal/jobs/{job_id}/reference")
    def worker_reference(job=Depends(worker_job)):
        path = store.reference_path(job.id)
        if not path.is_file():
            raise HTTPException(410, "Reference is gone.")
        store.mark_processing(job.id, "preparing")
        return FileResponse(path, media_type="audio/wav")

    @app.post("/internal/jobs/{job_id}/progress", status_code=204)
    async def worker_progress(request: Request, job=Depends(worker_job)):
        try:
            stage = (await request.json()).get("stage")
        except ValueError:
            stage = None
        if stage not in STAGES:
            raise HTTPException(400, "Unknown stage.")
        await run_in_threadpool(store.mark_processing, job.id, stage)
        return Response(status_code=204)

    @app.put("/internal/jobs/{job_id}/result", status_code=204)
    async def worker_result(request: Request, job=Depends(worker_job)):
        partial = store.dir(job.id) / f"upload-{uuid.uuid4().hex}.part"
        try:
            try:
                size = await save_body(request, partial, settings.max_result_bytes)
            except BodyTooLarge as error:
                raise HTTPException(413, "Result too large.") from error
            if not await run_in_threadpool(probe_mp3, partial):
                raise HTTPException(422, "Result is not a valid MP3.")
            partial.replace(store.result_path(job.id))
            if not await run_in_threadpool(store.complete, job.id, size):
                store.result_path(job.id).unlink(missing_ok=True)
                raise HTTPException(409, "This job is not running.")
        finally:
            partial.unlink(missing_ok=True)
        return Response(status_code=204)

    @app.api_route("/api/{_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
    def api_not_found(_path: str):
        raise user_error(404, "not_found", "Not found.")

    if settings.frontend_dist and settings.frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app


def _configure_logging():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def __getattr__(name):
    # `uvicorn backend.main:app` builds the app lazily so importing this module in tests has no side effects.
    if name == "app":
        _configure_logging()
        app = create_app()
        globals()["app"] = app
        return app
    raise AttributeError(name)
