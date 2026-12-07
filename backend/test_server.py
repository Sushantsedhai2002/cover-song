import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

from backend.server import JobManager, LocalServer, MAX_PENDING, MAX_UPLOAD


def recording():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * 1600)
    # Silence is intentional: the web layer must not reject voice quality.
    return stream.getvalue()


class LocalAppTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "songs").mkdir()
        (self.root / "songs" / "test_song.wav").write_bytes(recording())
        (self.root / "songs" / "notes.txt").write_text("not audio")
        (self.root / "songs" / "linked.wav").symlink_to(self.root / "songs" / "test_song.wav")
        (self.root / "frontend").mkdir()
        (self.root / "frontend" / "index.html").write_text("<h1>Local studio</h1>")
        (self.root / "cover.py").write_text(
            "import argparse, pathlib, time\n"
            "p = argparse.ArgumentParser()\n"
            "for flag in ['song', 'voice', 'out', 'run-dir', 'vocal-source', 'reverb']:\n"
            "    p.add_argument('--' + flag, required=True)\n"
            "a = p.parse_args()\n"
            "time.sleep(0.15)\n"
            "work = pathlib.Path(a.run_dir)\n"
            "work.mkdir(parents=True)\n"
            "(work / 'marker').write_text(a.voice)\n"
            "pathlib.Path(a.out).write_bytes(b'0123456789')\n"
        )
        self.manager = JobManager(self.root)
        self.server = LocalServer(0, self.manager)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.song_id = next(iter(self.manager.songs()))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.manager.close()
        self.thread.join()
        self.temporary.cleanup()

    def request(self, method="GET", path="/api/songs", body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        connection.close()
        return result

    def submit(self, data=None):
        status, _, body = self.request("POST", f"/api/jobs?song_id={self.song_id}",
                                       recording() if data is None else data,
                                       {"X-Cover-Request": "1"})
        self.assertEqual(status, 202, body)
        return json.loads(body)

    def wait_for(self, job_id, statuses):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            job = self.manager.get(job_id)
            if job["status"] in statuses:
                return job
            time.sleep(0.02)
        self.fail(f"Job did not reach {statuses}: {self.manager.get(job_id)}")

    def test_catalog_and_static_security_headers(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, _, body = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["songs"], [{"id": self.song_id, "name": "test song"}])
        status, headers, body = self.request(path="/")
        self.assertEqual(status, 200)
        self.assertIn(b"Local studio", body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_other_sites_and_rebinding_are_rejected(self):
        for headers in [
            {"Host": "evil.example"},
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Origin": "http://127.0.0.1:1234"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ]:
            with self.subTest(headers=headers):
                self.assertEqual(self.request(headers=headers)[0], 403)
        self.assertEqual(self.request(headers={"Origin": f"http://127.0.0.1:{self.port}"})[0], 200)
        self.assertEqual(self.request("OPTIONS")[0], 403)

    def test_mutation_requires_custom_header(self):
        self.assertEqual(self.request("POST", f"/api/jobs?song_id={self.song_id}", recording())[0], 403)
        self.assertEqual(self.manager.history(), [])

    def test_unknown_paths_and_song_paths_are_not_exposed(self):
        for path in ["/cover.py", "/../cover.py", "/%2e%2e/cover.py", "/songs/test_song.wav", "/backend/data", "/api/jobs/../../cover.py"]:
            with self.subTest(path=path):
                self.assertEqual(self.request(path=path)[0], 404)
        status, _, _ = self.request("POST", "/api/jobs?song_id=../../cover.py", recording(), {"X-Cover-Request": "1"})
        self.assertEqual(status, 404)

    def test_upload_limits_and_ambiguous_framing(self):
        for headers, expected in [
            ({"Content-Length": str(MAX_UPLOAD + 1)}, 413),
            ({"Content-Length": "0"}, 413),
            ({"Content-Length": "-1"}, 411),
            ({"Transfer-Encoding": "chunked"}, 411),
        ]:
            with self.subTest(headers=headers):
                status, _, _ = self.request("POST", f"/api/jobs?song_id={self.song_id}", b"", {"X-Cover-Request": "1", **headers})
                self.assertEqual(status, expected)
        self.assertEqual(self.manager.history(), [])

    def test_queue_limits_include_uploads(self):
        for _ in range(MAX_PENDING):
            self.manager.reserve(self.song_id)
        status, _, _ = self.request("POST", f"/api/jobs?song_id={self.song_id}", recording(), {"X-Cover-Request": "1"})
        self.assertEqual(status, 429)

    def test_silent_audio_generates_isolated_jobs_and_range_playback(self):
        first = self.submit()
        second = self.submit()
        self.assertNotEqual(first["id"], second["id"])
        for submitted in (first, second):
            job = self.wait_for(submitted["id"], {"completed", "failed"})
            self.assertEqual(job["status"], "completed", job)
            folder = self.manager.data / job["id"]
            self.assertEqual((folder / "work" / "marker").read_text(), str(folder / "reference.wav"))
            self.assertEqual((folder.stat().st_mode & 0o777), 0o700)
            self.assertEqual(self.request(path=f"/api/jobs/{job['id']}")[0], 200)
            status, headers, data = self.request(path=job["result_url"], headers={"Range": "bytes=2-5"})
            self.assertEqual((status, data), (206, b"2345"))
            self.assertEqual(headers["Content-Range"], "bytes 2-5/10")
            self.assertEqual(self.request(path=job["result_url"], headers={"Range": "bytes=-3"})[2], b"789")
            self.assertEqual(self.request(path=job["result_url"], headers={"Range": "bytes=99-"})[0], 416)
            self.assertEqual(self.request(path=job["result_url"])[2], b"0123456789")
        self.assertEqual(len(json.loads(self.request(path="/api/jobs")[2])["jobs"]), 2)

    def test_unreadable_audio_fails_without_running_conversion(self):
        job = self.submit(b"not an audio container")
        result = self.wait_for(job["id"], {"failed"})
        self.assertIn("could not be opened", result["error"])
        self.assertFalse((self.manager.data / job["id"] / "cover.mp3").exists())
        self.assertEqual(self.request(path=f"/api/jobs/{job['id']}/audio")[0], 409)

    def test_playlists_cannot_read_other_files(self):
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\nhttp://127.0.0.1:1/private.wav\n#EXT-X-ENDLIST\n"
        job = self.submit(playlist)
        self.assertEqual(self.wait_for(job["id"], {"failed"})["status"], "failed")

    def test_pipeline_failure_is_reported(self):
        (self.root / "cover.py").write_text("raise RuntimeError('test conversion failure')\n")
        job = self.submit()
        result = self.wait_for(job["id"], {"failed"})
        self.assertIn("Conversion failed", result["error"])
        self.assertIn("test conversion failure", (self.manager.data / job["id"] / "pipeline.log").read_text())

    def test_conversion_timeout_terminates_worker_process(self):
        with patch("backend.server.JOB_TIMEOUT", 0.01):
            job = self.submit()
            result = self.wait_for(job["id"], {"failed"})
        self.assertIn("processing limit", result["error"])

    def test_restart_preserves_completed_jobs_and_fails_unfinished_jobs(self):
        done = self.submit()
        self.wait_for(done["id"], {"completed"})
        unfinished = self.manager.reserve(self.song_id)
        restored = JobManager(self.root, start_worker=False)
        try:
            self.assertEqual(restored.get(done["id"])["status"], "completed")
            self.assertEqual(restored.get(unfinished["id"])["status"], "failed")
        finally:
            restored.close()

    def test_shutdown_terminates_conversion(self):
        (self.root / "cover.py").write_text("import time\ntime.sleep(60)\n")
        job = self.submit()
        self.wait_for(job["id"], {"processing"})
        deadline = time.monotonic() + 5
        process = None
        while time.monotonic() < deadline:
            with self.manager.lock:
                process = self.manager.process
            if process and str(self.root / "cover.py") in process.args:
                break
            time.sleep(0.02)
        self.assertIsNotNone(process)
        self.manager.close()
        self.assertIsNotNone(process.poll())
        self.assertEqual(self.manager.get(job["id"])["status"], "failed")


if __name__ == "__main__":
    unittest.main()
