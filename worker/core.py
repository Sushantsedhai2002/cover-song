"""GPU worker core: fetch reference -> run cover.py -> upload MP3. Standard library only.

The job input comes from the backend (through RunPod). It is still validated here: URLs must
point at an allowed backend origin, the song must be a plain file in the songs directory, and
nothing from the input reaches a shell.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
SONG_FILE = re.compile(r"^[A-Za-z0-9_.-]{1,128}\.(wav|mp3|flac)$")
TOKEN = re.compile(r"^[0-9]{1,12}\.[A-Za-z0-9_-]{20,100}$")
MAX_REFERENCE_BYTES = 20 * 1024 * 1024
MAX_RESULT_BYTES = 64 * 1024 * 1024

# cover.py log line fragments -> progress stage shown to the user.
STAGE_MARKERS = (
    ("--_sep", "separating"),
    ("vc_batch", "converting"),
    ("level match", "mixing"),
    ("-b:a", "mixing"),
)


class WorkerError(Exception):
    pass


@dataclass
class WorkerConfig:
    allowed_origins: set[str] = field(default_factory=set)
    songs_dir: Path = ROOT / "songs"
    cover_script: Path = ROOT / "cover.py"
    python: str = sys.executable
    timeout: int = 30 * 60
    tmp_dir: str | None = None
    # Most listeners are on phones and mobile data: 128 kbit/s is ~1 MB a minute instead of 2.4.
    mp3_bitrate: str = "128k"

    @classmethod
    def from_env(cls) -> "WorkerConfig":
        bitrate = os.environ.get("WORKER_MP3_BITRATE", "128k")
        if not re.fullmatch(r"(6[4-9]|[7-9][0-9]|[12][0-9]{2}|3[01][0-9]|320)k", bitrate):
            raise WorkerError("WORKER_MP3_BITRATE must be between 64k and 320k")
        origins = {o.strip().rstrip("/") for o in os.environ.get("WORKER_ALLOWED_ORIGINS", "").split(",") if o.strip()}
        if not origins:
            raise WorkerError("WORKER_ALLOWED_ORIGINS is not set")
        return cls(
            allowed_origins=origins,
            songs_dir=Path(os.environ.get("WORKER_SONGS_DIR", ROOT / "songs")).resolve(),
            cover_script=Path(os.environ.get("WORKER_COVER_SCRIPT", ROOT / "cover.py")).resolve(),
            python=os.environ.get("WORKER_PYTHON", sys.executable),
            timeout=int(os.environ.get("WORKER_JOB_TIMEOUT", 30 * 60)),
            tmp_dir=os.environ.get("WORKER_TMP") or None,
            mp3_bitrate=bitrate,
        )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect could point the token somewhere else


_opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


def _log(message: str) -> None:
    print(f"[worker] {message}", flush=True)


def validate(inp: dict, config: WorkerConfig) -> dict:
    if not isinstance(inp, dict):
        raise WorkerError("input must be an object")
    job_id, song_file, token = inp.get("job_id"), inp.get("song_file"), inp.get("token")
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        raise WorkerError("invalid job_id")
    if not isinstance(song_file, str) or not SONG_FILE.fullmatch(song_file) or ".." in song_file:
        raise WorkerError("invalid song_file")
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise WorkerError("invalid token")
    urls = {}
    for key, suffix in (("reference_url", "reference"), ("progress_url", "progress"), ("result_url", "result")):
        url = inp.get(key)
        parts = urlsplit(url) if isinstance(url, str) else None
        if (parts is None or parts.scheme not in {"https", "http"} or parts.query or parts.fragment
                or parts.username or parts.password
                or f"{parts.scheme}://{parts.netloc}" not in config.allowed_origins
                or parts.path != f"/internal/jobs/{job_id}/{suffix}"):
            raise WorkerError(f"{key} is not an allowed backend URL")
        if parts.scheme == "http" and parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise WorkerError(f"{key} must use https")
        urls[key] = url
    songs_dir = config.songs_dir.resolve()
    song = (songs_dir / song_file).resolve()
    if song.parent != songs_dir or not song.is_file():
        raise WorkerError(f"song not available on this worker: {song_file}")
    return {"job_id": job_id, "token": token, "song": song, **urls}


def _request(url: str, token: str, *, method="GET", data=None, headers=None, timeout=60):
    request = urllib.request.Request(url, method=method, data=data,
                                     headers={"Authorization": f"Bearer {token}", **(headers or {})})
    return _opener.open(request, timeout=timeout)


def download(url: str, token: str, target: Path) -> None:
    try:
        with _request(url, token) as response, target.open("wb") as out:
            total = 0
            while chunk := response.read(64 * 1024):
                total += len(chunk)
                if total > MAX_REFERENCE_BYTES:
                    raise WorkerError("reference too large")
                out.write(chunk)
    except urllib.error.HTTPError as error:
        raise WorkerError(f"reference download failed: HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise WorkerError(f"reference download failed: {type(error).__name__}") from error


def upload(url: str, token: str, path: Path) -> None:
    size = path.stat().st_size
    if not 0 < size <= MAX_RESULT_BYTES:
        raise WorkerError(f"result has unexpected size {size}")
    last_error = None
    for attempt in range(3):
        try:
            with path.open("rb") as body:
                with _request(url, token, method="PUT", data=body, timeout=300,
                              headers={"Content-Type": "audio/mpeg", "Content-Length": str(size)}):
                    return
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise WorkerError(f"result upload rejected: HTTP {error.code}") from error
            last_error = error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = error
        time.sleep(2 * (attempt + 1))
    raise WorkerError(f"result upload failed: {type(last_error).__name__}")


def report(url: str, token: str, stage: str) -> None:
    """Best-effort progress update; never fails the job."""
    try:
        with _request(url, token, method="POST", data=json.dumps({"stage": stage}).encode(), timeout=10,
                      headers={"Content-Type": "application/json"}):
            pass
    except (urllib.error.URLError, TimeoutError, OSError):
        pass


def run_cover(config: WorkerConfig, song: Path, reference: Path, output: Path, run_dir: Path, on_stage) -> None:
    command = [config.python, str(config.cover_script), "--song", str(song), "--voice", str(reference),
               "--out", str(output), "--run-dir", str(run_dir),
               # Isolated, de-reverbed lead (cover.py's default): stacked backing vocals in the full
               # stem made Seed-VC sound robotic. Lines the splitter calls backing are lost (see README).
               "--vocal-source", "lead", "--mp3-bitrate", config.mp3_bitrate]
    tail: deque[str] = deque(maxlen=40)
    process = subprocess.Popen(command, cwd=config.cover_script.parent, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    timed_out = threading.Event()

    def kill():
        timed_out.set()
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    timer = threading.Timer(config.timeout, kill)
    timer.start()
    try:
        assert process.stdout is not None
        for raw in process.stdout:
            line = raw.decode(errors="replace").rstrip()
            print(line, flush=True)  # RunPod captures worker stdout as logs
            tail.append(line)
            for marker, stage in STAGE_MARKERS:
                if marker in line:
                    on_stage(stage)
                    break
        code = process.wait()
    finally:
        timer.cancel()
        if process.poll() is None:
            kill()
            process.wait()
    if timed_out.is_set():
        raise WorkerError(f"cover.py exceeded {config.timeout} s")
    if code != 0 or not output.is_file():
        raise WorkerError(f"cover.py exited with {code}: " + " | ".join(list(tail)[-5:]))


def run_job(inp: dict, config: WorkerConfig) -> dict:
    job = validate(inp, config)
    started = time.time()
    current = {"stage": None}

    def on_stage(stage):
        if stage != current["stage"]:
            current["stage"] = stage
            report(job["progress_url"], job["token"], stage)

    workdir = Path(tempfile.mkdtemp(prefix="cover-", dir=config.tmp_dir))
    try:
        reference = workdir / "reference.wav"
        output = workdir / "cover.mp3"
        _log(f"job {job['job_id']}: {job['song'].name}")
        download(job["reference_url"], job["token"], reference)
        on_stage("preparing")
        run_cover(config, job["song"], reference, output, workdir / "run", on_stage)
        on_stage("uploading")
        upload(job["result_url"], job["token"], output)
        seconds = round(time.time() - started, 1)
        _log(f"job {job['job_id']} done in {seconds} s")
        return {"ok": True, "seconds": seconds}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)  # the user's voice never stays on the worker
