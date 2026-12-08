"""Job store, quotas and the scheduler that feeds the GPU service."""

from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

from sqlalchemy import func, select

from .catalog import Song
from .config import Settings
from .db import ACTIVE, Job
from .dispatch import COMPLETED, FAILED, QUEUED, RUNNING, UNKNOWN, DispatchError, Dispatcher
from .security import worker_token

log = logging.getLogger("cover.jobs")

HOUR = 3600
DAY = 24 * HOUR
STAGES = {"preparing", "separating", "converting", "mixing", "uploading"}
ROW_RETENTION = 30 * DAY

MSG_FAILED = "Something went wrong while making your cover. Please try again."
MSG_TIMEOUT = "Your cover took too long to make. Please try again."
MSG_BUSY = "The studio was too busy to start your cover. Please try again later."
MSG_RESTARTED = "The studio restarted while making your cover. Please try again."
MSG_SONG_GONE = "This song is no longer available."
# Job errors are stored as English text; the code lets the browser show them in Nepali.
ERROR_CODES = {MSG_FAILED: "job_failed", MSG_TIMEOUT: "job_timeout", MSG_BUSY: "job_busy",
               MSG_RESTARTED: "job_restarted", MSG_SONG_GONE: "song_gone"}

# Until enough covers have finished to measure it, assume a cover takes this long on the GPU.
DEFAULT_JOB_SECONDS = 240.0


class QuotaError(Exception):
    def __init__(self, message: str, retry_after: int, code: str):
        super().__init__(message)
        self.retry_after = retry_after
        self.code = code


class JobStore:
    def __init__(self, settings: Settings, session_factory, songs: dict[str, Song]):
        self.settings = settings
        self.sessions = session_factory
        self.songs = songs
        # Quota checks and inserts are serialised: one backend process owns the queue.
        self.create_lock = threading.Lock()
        self._job_seconds = (0.0, DEFAULT_JOB_SECONDS)  # (measured at, typical GPU seconds per cover)
        (settings.data_dir / "jobs").mkdir(parents=True, exist_ok=True, mode=0o700)
        (settings.data_dir / "tmp").mkdir(parents=True, exist_ok=True, mode=0o700)

    # ------------------------------------------------------------------ paths
    def dir(self, job_id: str) -> Path:
        return self.settings.data_dir / "jobs" / job_id

    def reference_path(self, job_id: str) -> Path:
        return self.dir(job_id) / "reference.wav"

    def result_path(self, job_id: str) -> Path:
        return self.dir(job_id) / "cover.mp3"

    def video_path(self, job_id: str) -> Path:
        return self.dir(job_id) / "share.mp4"

    # ------------------------------------------------------------------ quotas
    def check_quota(self, session_key: str, ip_key: str, now: float | None = None) -> None:
        s = self.settings
        now = now or time.time()
        with self.sessions() as db:
            def count(*conditions, since=None):
                query = select(func.count()).select_from(Job).where(*conditions)
                if since is not None:
                    query = query.where(Job.created_at >= since)
                return db.scalar(query) or 0

            if count(Job.session_key == session_key, Job.status.in_(ACTIVE)) >= s.max_active_per_session:
                raise QuotaError("You already have a cover in progress. Wait for it to finish first.", 60, "active_session")
            if count(Job.ip_key == ip_key, Job.status.in_(ACTIVE)) >= s.max_active_per_ip:
                raise QuotaError("Too many covers are in progress from your network. Please wait a little.", 120,
                                 "active_ip")
            if count(Job.ip_key == ip_key, since=now - HOUR) >= s.ip_hourly_limit:
                raise QuotaError("You've made a lot of covers this hour. Please try again later.", HOUR, "hourly_limit")
            if (count(Job.ip_key == ip_key, since=now - DAY) >= s.ip_daily_limit
                    or count(Job.session_key == session_key, since=now - DAY) >= s.session_daily_limit):
                raise QuotaError("You've reached today's cover limit. Please come back tomorrow.", 6 * HOUR, "daily_limit")
            if count(since=now - DAY) >= s.global_daily_limit:
                raise QuotaError("The studio has reached today's limit. Please come back tomorrow.", 6 * HOUR,
                                 "global_limit")
            if count(Job.status == "queued") >= s.max_queued:
                raise QuotaError("The studio is very busy right now. Please try again in a few minutes.", 300, "queue_full")

    def create(self, *, session_key: str, ip_key: str, song: Song, reference: Path, seconds: float) -> dict:
        """Atomically re-check quotas, then move the decoded reference into a new job."""
        with self.create_lock:
            self.check_quota(session_key, ip_key)
            job_id = uuid.uuid4().hex
            folder = self.dir(job_id)
            folder.mkdir(mode=0o700)
            reference.replace(self.reference_path(job_id))
            job = Job(id=job_id, session_key=session_key, ip_key=ip_key, song_id=song.id, status="queued",
                      reference_seconds=round(seconds, 2), created_at=time.time())
            with self.sessions() as db:
                db.add(job)
                db.commit()
            log.info("job %s queued song=%s", job_id, song.id)
            return self.public(job)

    # ------------------------------------------------------------------ reads
    def get_owned(self, job_id: str, session_key: str) -> Job | None:
        with self.sessions() as db:
            job = db.get(Job, job_id)
            if job is None or job.session_key != session_key or job.status == "deleted":
                return None
            return job

    def get(self, job_id: str) -> Job | None:
        with self.sessions() as db:
            return db.get(Job, job_id)

    def list_owned(self, session_key: str, limit: int = 20) -> list[dict]:
        with self.sessions() as db:
            jobs = db.scalars(select(Job).where(Job.session_key == session_key, Job.status != "deleted")
                              .order_by(Job.created_at.desc()).limit(limit)).all()
            return [self.public(job, db=db) for job in jobs]

    def typical_job_seconds(self, db) -> float:
        """Median dispatch-to-finish time of the last 20 covers, re-measured once a minute."""
        measured_at, seconds = self._job_seconds
        now = time.time()
        if now - measured_at < 60:
            return seconds
        rows = db.execute(select(Job.dispatched_at, Job.finished_at)
                          .where(Job.status.in_(("completed", "expired")), Job.dispatched_at.is_not(None))
                          .order_by(Job.finished_at.desc()).limit(20)).all()
        durations = sorted(f - d for d, f in rows if f and d and f > d)
        if len(durations) >= 3:
            seconds = durations[len(durations) // 2]
        self._job_seconds = (now, seconds)
        return seconds

    def eta_seconds(self, db, job: Job, position: int | None) -> int | None:
        """Rough time until the cover is ready, shown as "about N minutes"."""
        typical = self.typical_job_seconds(db)
        if job.status == "queued" and position:
            rounds = (position - 1) // max(1, self.settings.max_concurrent_jobs) + 1
            return int(rounds * typical + typical / 2)  # wait for slots, then its own run
        if job.status in ("dispatched", "processing"):
            elapsed = time.time() - (job.dispatched_at or time.time())
            return int(max(20.0, typical - elapsed))
        return None

    def public(self, job: Job, db=None) -> dict:
        if db is None:
            with self.sessions() as owned:
                return self.public(job, db=owned)
        song = self.songs.get(job.song_id)
        error = job.error if job.status == "failed" else None
        data = {
            "id": job.id,
            "song": song.public() if song else {"id": job.song_id, "title": job.song_id, "artist": ""},
            "status": job.status,
            "stage": job.stage if job.status in ACTIVE else None,
            "error": error,
            "error_code": ERROR_CODES.get(error or "", "job_failed") if error else None,
            "created_at": job.created_at,
            "finished_at": job.finished_at,
            "audio_url": f"/api/jobs/{job.id}/audio" if job.status == "completed" else None,
            "expires_at": (job.finished_at + self.settings.result_retention_hours * HOUR)
            if job.status == "completed" and job.finished_at else None,
            "audio_bytes": job.result_bytes if job.status == "completed" else None,
            "queue_position": None,
            "eta_seconds": None,
        }
        if job.status == "queued":
            data["queue_position"] = self._position(db, job)
        if job.status in ACTIVE:
            data["eta_seconds"] = self.eta_seconds(db, job, data["queue_position"])
        return data

    @staticmethod
    def _position(db, job: Job) -> int:
        ahead = db.scalar(select(func.count()).select_from(Job)
                          .where(Job.status == "queued", Job.created_at < job.created_at)) or 0
        return ahead + 1

    # ------------------------------------------------------------------ transitions
    def _transition(self, job_id: str, allowed: tuple[str, ...], **changes) -> bool:
        with self.sessions() as db:
            job = db.get(Job, job_id)
            if job is None or job.status not in allowed:
                return False
            for key, value in changes.items():
                setattr(job, key, value)
            db.commit()
            return True

    def mark_processing(self, job_id: str, stage: str | None = None) -> bool:
        changes = {"status": "processing"}
        if stage:
            changes["stage"] = stage
        return self._transition(job_id, ("dispatched", "processing"), **changes)

    def complete(self, job_id: str, size: int) -> bool:
        ok = self._transition(job_id, ("dispatched", "processing"), status="completed", stage=None,
                              result_bytes=size, finished_at=time.time())
        if ok:
            self.reference_path(job_id).unlink(missing_ok=True)  # voice data is not kept
            log.info("job %s completed (%d bytes)", job_id, size)
        return ok

    def fail(self, job_id: str, message: str = MSG_FAILED) -> bool:
        ok = self._transition(job_id, ACTIVE, status="failed", stage=None, error=message, finished_at=time.time())
        if ok:
            self.reference_path(job_id).unlink(missing_ok=True)
            log.info("job %s failed: %s", job_id, message)
        return ok

    def delete(self, job_id: str) -> str | None:
        """Owner deletion. Returns the remote id to cancel, if the job was running."""
        with self.sessions() as db:
            job = db.get(Job, job_id)
            if job is None:
                return None
            remote = job.remote_id if job.status in ACTIVE else None
            job.status, job.stage, job.error = "deleted", None, None
            db.commit()
        shutil.rmtree(self.dir(job_id), ignore_errors=True)
        return remote


class Scheduler:
    """One tick: expire, dispatch, poll, clean up. Runs on a background thread."""

    def __init__(self, store: JobStore, dispatcher: Dispatcher):
        self.store = store
        self.settings = store.settings
        self.dispatcher = dispatcher
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.last_cleanup = 0.0

    def start(self) -> None:
        self.recover()
        self.thread = threading.Thread(target=self._run, name="cover-scheduler", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=15)
        self.dispatcher.close()

    def _run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:  # keep the loop alive; the next tick retries
                log.exception("scheduler tick failed")
            self.stop_event.wait(self.settings.poll_interval_seconds)

    def recover(self) -> None:
        """Local subprocesses do not survive a restart; RunPod jobs do and keep being polled."""
        if self.settings.dispatch_mode != "local":
            return
        with self.store.sessions() as db:
            stranded = db.scalars(select(Job.id).where(Job.status.in_(("dispatched", "processing")))).all()
        for job_id in stranded:
            self.store.fail(job_id, MSG_RESTARTED)

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        s = self.settings
        store = self.store
        with store.sessions() as db:
            stale = db.scalars(select(Job.id).where(Job.status == "queued",
                                                    Job.created_at < now - s.queue_ttl_seconds)).all()
            running = db.scalars(select(Job).where(Job.status.in_(("dispatched", "processing")))).all()
            queued = db.scalars(select(Job).where(Job.status == "queued").order_by(Job.created_at)).all()
        for job_id in stale:
            store.fail(job_id, MSG_BUSY)

        # Poll and time out running jobs.
        active = 0
        for job in running:
            if job.dispatched_at and now - job.dispatched_at > s.job_timeout_seconds + s.queue_ttl_seconds:
                self.dispatcher.cancel(job.remote_id or "")
                store.fail(job.id, MSG_TIMEOUT)
                continue
            try:
                state = self.dispatcher.status(job.remote_id or "")
            except DispatchError as error:
                log.warning("status check failed for %s: %s", job.id, error)
                active += 1
                continue
            if state == RUNNING:
                store.mark_processing(job.id)
                active += 1
            elif state == QUEUED:
                active += 1
            elif state == COMPLETED:
                # The worker uploads before finishing, so a missing upload means it failed.
                if store.get(job.id).status != "completed":
                    store.fail(job.id)
            elif state in (FAILED, UNKNOWN):
                store.fail(job.id)

        # Dispatch queued jobs while GPU slots are free.
        for job in queued:
            if job.id in stale:
                continue
            if active >= s.max_concurrent_jobs:
                break
            payload = self.payload(job, now)
            if payload is None:
                store.fail(job.id, MSG_SONG_GONE)
                continue
            try:
                remote_id = self.dispatcher.submit(job.id, payload)
            except DispatchError as error:
                log.warning("dispatch failed for %s: %s", job.id, error)
                with store.sessions() as db:
                    row = db.get(Job, job.id)
                    row.dispatch_attempts += 1
                    attempts = row.dispatch_attempts
                    db.commit()
                if attempts >= 5:
                    store.fail(job.id, MSG_BUSY)
                break  # back off until the next tick
            if store._transition(job.id, ("queued",), status="dispatched", remote_id=remote_id,
                                 dispatched_at=time.time()):
                active += 1
            else:  # deleted while submitting
                self.dispatcher.cancel(remote_id)

        if now - self.last_cleanup > 600:
            self.cleanup(now)
            self.last_cleanup = now

    def payload(self, job: Job, now: float) -> dict | None:
        song = self.store.songs.get(job.song_id)
        if song is None:
            return None
        base = f"{self.settings.callback_base}/internal/jobs/{job.id}"
        ttl = self.settings.queue_ttl_seconds + self.settings.job_timeout_seconds + 600
        return {
            "job_id": job.id,
            "song_file": song.file,
            "reference_url": f"{base}/reference",
            "progress_url": f"{base}/progress",
            "result_url": f"{base}/result",
            "token": worker_token(self.settings.secret_key, job.id, ttl, now=now),
        }

    def cleanup(self, now: float) -> None:
        s = self.settings
        store = self.store
        with store.sessions() as db:
            expired = db.scalars(select(Job).where(
                Job.status == "completed",
                Job.finished_at < now - s.result_retention_hours * HOUR)).all()
            for job in expired:
                job.status = "expired"
            # Failed jobs keep their worker.log for a while for debugging; their voice data is already gone.
            failed = db.scalars(select(Job.id).where(
                Job.status == "failed", Job.finished_at < now - s.result_retention_hours * HOUR)).all()
            old = db.scalars(select(Job).where(Job.created_at < now - ROW_RETENTION)).all()
            for job in old:
                db.delete(job)
            db.commit()
        for job in expired:
            shutil.rmtree(store.dir(job.id), ignore_errors=True)
        for job_id in failed:
            shutil.rmtree(store.dir(job_id), ignore_errors=True)
        for job in old:
            shutil.rmtree(store.dir(job.id), ignore_errors=True)
        # Abandoned partial uploads.
        for path in (s.data_dir / "tmp").iterdir():
            try:
                if path.stat().st_mtime < now - HOUR:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
