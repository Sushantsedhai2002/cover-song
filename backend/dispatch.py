"""Hand jobs to a GPU worker: RunPod Serverless in production, a local subprocess in development.

Both run the same worker code (worker/core.py), which fetches the reference from and uploads
the result to this backend's /internal endpoints using a per-job token.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
from pathlib import Path
from typing import Protocol

import httpx

from .config import ROOT, Settings

log = logging.getLogger("cover.dispatch")

# Normalised remote states.
QUEUED, RUNNING, COMPLETED, FAILED, UNKNOWN = "queued", "running", "completed", "failed", "unknown"


class DispatchError(RuntimeError):
    pass


class Dispatcher(Protocol):
    def submit(self, job_id: str, payload: dict) -> str: ...
    def status(self, remote_id: str) -> str: ...
    def cancel(self, remote_id: str) -> None: ...
    def close(self) -> None: ...


class RunPodDispatcher:
    """RunPod Serverless queue endpoint: /run, /status/{id}, /cancel/{id}."""

    STATES = {"IN_QUEUE": QUEUED, "IN_PROGRESS": RUNNING, "COMPLETED": COMPLETED,
              "FAILED": FAILED, "CANCELLED": FAILED, "TIMED_OUT": FAILED}

    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client or httpx.Client(
            base_url=f"https://api.runpod.ai/v2/{settings.runpod_endpoint_id}",
            headers={"Authorization": f"Bearer {settings.runpod_api_key}"},
            timeout=httpx.Timeout(20.0),
        )

    def submit(self, job_id: str, payload: dict) -> str:
        body = {
            "input": payload,
            # RunPod enforces these independently of our own timeout sweep.
            "policy": {"executionTimeout": self.settings.job_timeout_seconds * 1000,
                       "ttl": (self.settings.queue_ttl_seconds + self.settings.job_timeout_seconds) * 1000},
        }
        try:
            response = self.client.post("/run", json=body)
            response.raise_for_status()
            remote_id = response.json()["id"]
        except (httpx.HTTPError, KeyError, ValueError) as error:
            raise DispatchError(f"RunPod submit failed: {type(error).__name__}") from error
        if not isinstance(remote_id, str) or not remote_id:
            raise DispatchError("RunPod returned no job id")
        return remote_id

    def status(self, remote_id: str) -> str:
        try:
            response = self.client.get(f"/status/{remote_id}")
            if response.status_code == 404:
                return UNKNOWN
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise DispatchError(f"RunPod status failed: {type(error).__name__}") from error
        state = self.STATES.get(data.get("status"), UNKNOWN)
        if state == FAILED:
            # Worker error text goes to the server log only, never to users.
            log.warning("RunPod job %s ended %s: %s", remote_id, data.get("status"), str(data.get("error"))[:500])
        return state

    def cancel(self, remote_id: str) -> None:
        try:
            self.client.post(f"/cancel/{remote_id}")
        except httpx.HTTPError:
            log.warning("RunPod cancel failed for %s", remote_id)

    def close(self) -> None:
        self.client.close()


class LocalDispatcher:
    """Runs worker/local.py with the ML virtualenv on this machine's GPU, one process per job."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.processes: dict[str, subprocess.Popen] = {}
        self.lock = threading.Lock()

    def submit(self, job_id: str, payload: dict) -> str:
        job_dir = self.settings.data_dir / "jobs" / job_id
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SECRET_", "RUNPOD_", "TURNSTILE_"))}
        env.update({
            "WORKER_ALLOWED_ORIGINS": self.settings.callback_base,
            "WORKER_SONGS_DIR": env.get("WORKER_SONGS_DIR", str(ROOT / "songs")),
            "WORKER_JOB_TIMEOUT": str(self.settings.job_timeout_seconds),
            "PYTHONUNBUFFERED": "1",
        })
        if self.settings.local_cover_script:
            env["WORKER_COVER_SCRIPT"] = self.settings.local_cover_script
        try:
            log_file = (job_dir / "worker.log").open("wb")
            with log_file:
                process = subprocess.Popen(
                    [self.settings.local_worker_python, "-m", "worker.local"],
                    cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=log_file, stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            assert process.stdin is not None
            process.stdin.write(json.dumps(payload).encode())
            process.stdin.close()
        except OSError as error:
            raise DispatchError(f"Local worker could not start: {error}") from error
        remote_id = f"local-{job_id}"
        with self.lock:
            self.processes[remote_id] = process
        return remote_id

    def status(self, remote_id: str) -> str:
        with self.lock:
            process = self.processes.get(remote_id)
        if process is None:
            return UNKNOWN  # e.g. the backend restarted while it ran
        code = process.poll()
        if code is None:
            return RUNNING
        with self.lock:
            self.processes.pop(remote_id, None)
        return COMPLETED if code == 0 else FAILED

    def cancel(self, remote_id: str) -> None:
        with self.lock:
            process = self.processes.pop(remote_id, None)
        if process and process.poll() is None:
            _kill_group(process)

    def close(self) -> None:
        with self.lock:
            processes = list(self.processes.values())
            self.processes.clear()
        for process in processes:
            if process.poll() is None:
                _kill_group(process)


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    except ProcessLookupError:
        pass


def make_dispatcher(settings: Settings) -> Dispatcher:
    if settings.dispatch_mode == "runpod":
        return RunPodDispatcher(settings)
    return LocalDispatcher(settings)


def job_dir(settings: Settings, job_id: str) -> Path:
    return settings.data_dir / "jobs" / job_id
