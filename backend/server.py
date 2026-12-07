"""Loopback-only web app. Run with: .venv/bin/python -m backend.server"""

import argparse
import fcntl
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
MAX_UPLOAD = 32 * 1024 * 1024
MAX_PENDING = 4
JOB_TIMEOUT = 60 * 60
AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus", ".webm", ".aac"}
ACTIVE = {"uploading", "queued", "processing"}
JOB_ID = re.compile(r"^[0-9a-f]{32}$")


class BusyError(Exception):
    pass


class JobManager:
    def __init__(self, root=ROOT, data=None, start_worker=True):
        self.root = Path(root)
        self.data = Path(data) if data else self.root / "backend" / "data"
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.jobs = {}
        self.queue = queue.Queue()
        self.stopping = threading.Event()
        self.process = None
        self.worker = None
        for path in self.data.glob("*/job.json"):
            try:
                job = json.loads(path.read_text())
                if job["id"] != path.parent.name or not JOB_ID.fullmatch(job["id"]):
                    continue
                if job["status"] in ACTIVE:
                    job.update(status="failed", error="The server stopped before this cover finished. Please try again.")
                self.jobs[job["id"]] = job
                self._save(job)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if start_worker:
            self.worker = threading.Thread(target=self._work, name="cover-worker", daemon=True)
            self.worker.start()

    def songs(self):
        folder = self.root / "songs"
        if not folder.exists():
            return {}
        return {
            hashlib.sha256(path.name.encode()).hexdigest()[:24]: path
            for path in sorted(folder.iterdir())
            if path.is_file() and not path.is_symlink() and path.suffix.lower() in AUDIO_EXTENSIONS
        }

    def _save(self, job):
        folder = self.data / job["id"]
        temporary = folder / "job.json.tmp"
        temporary.write_text(json.dumps(job))
        temporary.replace(folder / "job.json")

    def reserve(self, song_id):
        with self.lock:
            if self.stopping.is_set() or sum(j["status"] in ACTIVE for j in self.jobs.values()) >= MAX_PENDING:
                raise BusyError("The local queue is full. Wait for a cover to finish, then try again.")
            song = self.songs().get(song_id)
            if song is None:
                raise KeyError("Song not found. Refresh the song list.")
            job_id = uuid.uuid4().hex
            (self.data / job_id).mkdir(mode=0o700)
            job = {"id": job_id, "song_id": song_id, "song_name": song.stem.replace("_", " "),
                   "status": "uploading", "created_at": time.time(), "error": None}
            self.jobs[job_id] = job
            self._save(job)
            return dict(job)

    def update(self, job_id, **changes):
        with self.lock:
            self.jobs[job_id].update(changes)
            self._save(self.jobs[job_id])

    def submit(self, job_id):
        with self.lock:
            if self.stopping.is_set():
                self.update(job_id, status="failed", error="The server is shutting down. Please try again.")
                return
            self.update(job_id, status="queued")
            self.queue.put(job_id)

    def get(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            result = dict(job)
            if result["status"] == "completed":
                result["result_url"] = f"/api/jobs/{job_id}/audio"
            return result

    def history(self):
        with self.lock:
            return [self.get(job["id"]) for job in sorted(
                self.jobs.values(), key=lambda job: job["created_at"], reverse=True)[:50]]

    @staticmethod
    def _terminate(process):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            except ProcessLookupError:
                pass

    def _work(self):
        while not self.stopping.is_set():
            try:
                job_id = self.queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._generate(job_id)
            finally:
                self.queue.task_done()

    def _generate(self, job_id):
        folder = self.data / job_id
        process = None
        try:
            song = self.songs().get(self.get(job_id)["song_id"])
            if song is None:
                raise FileNotFoundError("Selected song is no longer available")
            # Use an argument list, trusted song paths, and server-generated paths only.
            command = [sys.executable, str(self.root / "cover.py"), "--song", str(song),
                       "--voice", str(folder / "reference.wav"), "--out", str(folder / "cover.mp3"),
                       "--run-dir", str(folder / "work"), "--vocal-source", "full", "--reverb", "0"]
            with (folder / "pipeline.log").open("wb") as log:
                with self.lock:
                    if self.stopping.is_set():
                        return
                    self.update(job_id, status="processing")
                    # Decode only audio containers, never playlists or network inputs.
                    # Limit decoded work without judging the user's singing or voice.
                    decode = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                              "-max_alloc", "67108864", "-protocol_whitelist", "file,pipe",
                              "-format_whitelist", "wav,mp3,flac,mov,matroska,webm,ogg,aac",
                              "-i", str(folder / "reference.audio"), "-t", "30", "-map", "0:a:0",
                              "-vn", "-ar", "44100", "-ac", "1", str(folder / "reference.wav")]
                    process = subprocess.Popen(decode, cwd=self.root, stdout=log,
                                               stderr=subprocess.STDOUT, start_new_session=True)
                    self.process = process
                try:
                    decode_code = process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    self._terminate(process)
                    self.update(job_id, status="failed", error="The audio file took too long to open. Try another recording.")
                    return
                if decode_code != 0:
                    self.update(job_id, status="failed", error="This audio file could not be opened. Try recording in the browser or choosing another audio file.")
                    return
                with self.lock:
                    if self.stopping.is_set():
                        return
                    process = subprocess.Popen(command, cwd=self.root, stdout=log,
                                               stderr=subprocess.STDOUT, start_new_session=True)
                    self.process = process
                try:
                    code = process.wait(timeout=JOB_TIMEOUT)
                except subprocess.TimeoutExpired:
                    self._terminate(process)
                    self.update(job_id, status="failed", error="This cover exceeded the one-hour processing limit.")
                    return
            if self.stopping.is_set():
                self.update(job_id, status="failed", error="The server stopped before this cover finished. Please try again.")
            elif code == 0 and (folder / "cover.mp3").is_file() and (folder / "cover.mp3").stat().st_size:
                self.update(job_id, status="completed")
            else:
                self.update(job_id, status="failed", error="Conversion failed. See this job's pipeline.log in backend/data for details.")
        except Exception:
            self.update(job_id, status="failed", error="The local pipeline could not start or finish. Check the server terminal and dependencies.")
            import traceback
            traceback.print_exc()
        finally:
            with self.lock:
                if self.process is process:
                    self.process = None

    def close(self):
        self.stopping.set()
        with self.lock:
            process = self.process
        if process:
            self._terminate(process)
        if self.worker:
            self.worker.join(timeout=10)
        with self.lock:
            for job_id, job in self.jobs.items():
                if job["status"] in ACTIVE:
                    self.update(job_id, status="failed", error="The server stopped before this cover finished. Please try again.")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, manager):
        self.manager = manager
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalCover"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Permissions-Policy", "microphone=(self)")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "media-src 'self' blob:; img-src 'self' data:; connect-src 'self'; "
                         "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        super().end_headers()

    def json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self, mutation=False):
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update({"localhost", "127.0.0.1"})
        host = self.headers.get("Host", "")
        # Host checks block DNS rebinding; Origin/Fetch Metadata block other websites.
        if len(self.headers.get_all("Host", [])) != 1 or host not in hosts:
            self.json(403, {"error": "Only localhost access is allowed."})
            return False
        origin = self.headers.get("Origin")
        if (origin is not None and origin != f"http://{host}") or self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            self.json(403, {"error": "Open this app directly on localhost."})
            return False
        if mutation and self.headers.get("X-Cover-Request") != "1":
            self.json(403, {"error": "Missing local app request header."})
            return False
        return True

    def do_OPTIONS(self):
        # Deliberately no CORS or cross-origin preflight support.
        self.json(403, {"error": "Cross-origin requests are disabled."})

    def do_GET(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        manager = self.server.manager
        if path == "/api/songs":
            self.json(200, {"songs": [{"id": key, "name": value.stem.replace("_", " ")}
                                      for key, value in manager.songs().items()]})
        elif path == "/api/jobs":
            self.json(200, {"jobs": manager.history()})
        elif re.fullmatch(r"/api/jobs/[0-9a-f]{32}(?:/audio)?", path):
            job_id = path.split("/")[3]
            job = manager.get(job_id)
            if job is None:
                self.json(404, {"error": "Cover not found."})
            elif path.endswith("/audio"):
                if job["status"] != "completed":
                    self.json(409, {"error": "This cover is not ready yet."})
                else:
                    self.file(manager.data / job_id / "cover.mp3", "audio/mpeg")
            else:
                self.json(200, job)
        elif path in {"/", "/app.js", "/styles.css"}:
            name = "index.html" if path == "/" else path[1:]
            self.file(manager.root / "frontend" / name, mimetypes.guess_type(name)[0] or "text/plain")
        else:
            self.json(404, {"error": "Not found."})

    def file(self, path, content_type):
        try:
            stream = path.open("rb")
        except OSError:
            self.json(404, {"error": "File not found."})
            return
        with stream:
            size = os.fstat(stream.fileno()).st_size
            start, end = 0, size - 1
            range_header = self.headers.get("Range")
            if range_header:
                match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", range_header)
                if match and any(match.groups()):
                    first, last = match.groups()
                    start = int(first) if first else max(0, size - int(last))
                    end = min(int(last), size - 1) if first and last else size - 1
                else:
                    start = size
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(206 if range_header else 200)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if range_header:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            stream.seek(start)
            remaining = end - start + 1
            try:
                while remaining:
                    chunk = stream.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_POST(self):
        if not self.allowed(mutation=True):
            return
        parsed = urlsplit(self.path)
        if parsed.path != "/api/jobs":
            self.json(404, {"error": "Not found."})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"\d{1,10}", lengths[0]):
            self.json(411, {"error": "A single Content-Length is required."})
            return
        size = int(lengths[0])
        if not 0 < size <= MAX_UPLOAD:
            self.json(413, {"error": "Choose a nonempty recording smaller than 32 MiB."})
            return
        song_ids = parse_qs(parsed.query).get("song_id", [])
        if len(song_ids) != 1:
            self.json(400, {"error": "Choose a song first."})
            return
        manager = self.server.manager
        try:
            job = manager.reserve(song_ids[0])
        except KeyError:
            self.json(404, {"error": "Song not found. Refresh the song list."})
            return
        except BusyError as error:
            self.json(429, {"error": str(error)})
            return
        reference = manager.data / job["id"] / "reference.audio"
        try:
            with reference.open("xb") as stream:
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(64 * 1024, remaining))
                    if not chunk:
                        raise ConnectionError("Upload interrupted")
                    stream.write(chunk)
                    remaining -= len(chunk)
        except (OSError, ConnectionError):
            reference.unlink(missing_ok=True)
            manager.update(job["id"], status="failed", error="The recording upload was interrupted. Please try again.")
            self.json(400, {"error": "Upload interrupted. Please try again."})
            return
        manager.submit(job["id"])
        self.json(202, manager.get(job["id"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    # Audio and intermediate files are private to the current OS user.
    os.umask(0o077)
    data = ROOT / "backend" / "data"
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    instance_lock = (data / ".server.lock").open("a")
    try:
        fcntl.flock(instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.exit(1, "The local studio is already running. Stop it before starting another instance.\n")
    manager = JobManager()
    try:
        server = LocalServer(args.port, manager)
    except OSError:
        manager.close()
        raise

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    print(f"Local cover studio: http://127.0.0.1:{server.server_port}", flush=True)
    print("Press Ctrl+C to stop. Conversion logs are in backend/data/<job-id>/pipeline.log.", flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        manager.close()
        instance_lock.close()


if __name__ == "__main__":
    main()
