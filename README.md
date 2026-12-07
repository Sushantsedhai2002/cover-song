# Cover Studio

Pick a song, sing for a few seconds, and get the song back in your voice. The conversion pipeline is `cover.py` (BS-RoFormer separation + Seed-VC singing voice conversion); this repo also contains the public website, API, and GPU worker around it.

```text
Browser ──HTTPS──▶ Caddy (TLS, static frontend, security headers)
                     │  /api/*, /internal/*
                     ▼
                   Backend (FastAPI, SQLite job queue, quotas, Turnstile)
                     │  /run, /status, /cancel           ▲ reference download, progress,
                     ▼                                    │ MP3 upload (per-job token)
                   RunPod Serverless ──▶ GPU worker (worker/handler.py → cover.py)
```

| Directory | What it is |
| --- | --- |
| `frontend/` | Vite + React + TypeScript single-page app |
| `backend/` | FastAPI API, job store and scheduler, upload validation, tests |
| `worker/` | RunPod Serverless handler and its Docker image; also runs locally |
| `catalog/songs.json` | The songs users can pick (id, title, artist, file name) |
| `deploy/` | Caddyfile, web image, docker-compose, `.env.example` |
| `cover.py`, `vc_batch.py` | The conversion pipeline (unchanged CLI) |

## How a cover is made

1. The browser gets an anonymous session cookie from `/api/config`, records 5–30 s of singing (or uploads a file), and solves Cloudflare Turnstile.
2. `POST /api/jobs` checks the request origin, Turnstile and quotas, then decodes the audio with ffmpeg into a mono WAV. Recordings that are too short or silent are rejected here, before any GPU time is spent. The job is stored as `queued`.
3. The scheduler (a thread in the backend) sends queued jobs to RunPod while fewer than `MAX_CONCURRENT_JOBS` are running. The job input holds no audio: only the song file name, three backend URLs, and a signed token valid for that one job.
4. The worker downloads the reference, runs `cover.py --vocal-source lead`, reports progress stages, and uploads the MP3. The backend accepts only a valid MP3, marks the job `completed`, and deletes the voice recording.
5. The browser polls the job and plays or downloads the cover. Covers are deleted after `RESULT_RETENTION_HOURS` (72 h by default), and owners can delete them sooner.

## Local development

Requirements: Python 3.12 (backend), the existing pipeline venv `.venv` (worker), Node 20+, and FFmpeg.

```bash
# once
uv venv --python 3.12 backend/.venv && uv pip install --python backend/.venv/bin/python -r backend/requirements-dev.txt
(cd frontend && npm ci)

# terminal 1: API on 127.0.0.1:8000, jobs run on this machine's GPU via .venv/bin/python
backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000

# terminal 2: frontend with hot reload, proxies /api to the backend
(cd frontend && npm run dev)       # open http://127.0.0.1:5173
```

In development, `DISPATCH_MODE=local` (the default) runs `python -m worker.local` once per job. This is the same worker code that runs on RunPod, and it talks to the backend over HTTP the same way. Turnstile is off unless `TURNSTILE_SECRET_KEY` is set, and the secret key is random per process. To serve the built app from the backend alone, run `npm run build` and set `FRONTEND_DIST=frontend/dist`.

Settings come from environment variables or `backend/.env`; see `deploy/.env.example`. Set `LOCAL_COVER_SCRIPT=worker/tests/fake_cover.py` to exercise the whole flow in seconds without the GPU.

### Tests

```bash
backend/.venv/bin/python -m pytest backend/tests worker/tests   # API, security, quotas, lifecycle, worker, end to end
.venv/bin/python -m unittest test_cover                          # pipeline helpers
(cd frontend && npm run build)                                    # type check + production build
```

## Deploying

### 1. RunPod GPU worker

1. **Network volume.** Create a RunPod network volume in the region your endpoint uses, and fill it (for example from a temporary Pod with the volume attached):
   ```text
   /runpod-volume/songs/                 the files named in catalog/songs.json
   /runpod-volume/models/separator/      contents of models/separator/
   /runpod-volume/models/hf/             contents of models/hf/ (Whisper, BigVGAN, CAMPPlus cache)
   /runpod-volume/seed-vc-checkpoints/   contents of seed-vc/checkpoints/
   /runpod-volume/work/                  optional: copy work/ so song stems need not be re-separated
   ```
2. **Image.** `docker build -f worker/Dockerfile -t <registry>/cover-worker:<tag> .`, then push it to a registry RunPod can pull from.
3. **Endpoint.** Create a Serverless endpoint with that image and the network volume. Choose a GPU with at least 16 GB (separation and conversion share it), and set the environment variable `WORKER_ALLOWED_ORIGINS=https://your-domain`. The worker refuses URLs for any other host. Set max workers to match `MAX_CONCURRENT_JOBS`. Idle timeout and FlashBoot trade cost against cold starts.

Every job loads the models again, because `cover.py` runs as a subprocess. Expect tens of seconds of loading before conversion starts.

### 2. Website and API

On a small Linux server with Docker, and a DNS A/AAAA record pointing the domain at it:

```bash
cp deploy/.env.example deploy/.env      # fill in DOMAIN, PUBLIC_URL, SECRET_KEY, Turnstile and RunPod keys
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

Caddy obtains and renews the TLS certificate automatically. Ports 80 and 443 must be reachable. The backend container is not published and stores its database and audio in the `backend-data` volume. Back up that volume if job history matters.

Production refuses to start without HTTPS URLs, a 32+ character `SECRET_KEY`, Turnstile keys and RunPod settings. Run exactly one backend process: the scheduler and the quota lock live in it.

## Security and abuse controls

- **Transport and browser:** HTTPS with HSTS; a strict CSP (own scripts plus Cloudflare Turnstile only); no framing; `nosniff`; no referrer; microphone allowed for this site only.
- **Sessions:** anonymous `__Host-` cookie that is `Secure`, `HttpOnly` and `SameSite=Lax`. The database stores only keyed hashes of session tokens and IP addresses, never the raw values. Jobs and audio are visible only to the session that created them.
- **CSRF:** state-changing requests need a custom header (forcing a CORS preflight, which is never approved) and a matching `Origin`, and are rejected when Fetch Metadata says cross-site. Hosts are allow-listed.
- **Abuse and cost:** Turnstile on every cover. Per-session and per-IP limits on active, hourly and daily covers, plus a global daily cap (`GLOBAL_DAILY_LIMIT`) as the hard budget guard. A queue-depth limit and an in-memory request-flood limiter. RunPod execution and queue timeouts in addition to the backend's own timeout sweep.
- **Uploads:** body size limits at Caddy and the backend. ffmpeg decodes with protocol and format whitelists (no playlists or network inputs) under CPU, memory, file-size and time limits. Client file names are never used.
- **Worker channel:** HMAC tokens bound to one job, with expiry, sent in a header and never in URLs or logs. The result must parse as MP3 and can be uploaded only once. The worker accepts URLs only for the configured origin, follows no redirects, takes song names only as plain files inside its songs directory, and deletes the user's voice after each job. The RunPod API key stays on the backend.
- **Privacy:** voice recordings are deleted when a job finishes (or fails). Covers expire after the retention window. Rows are purged after 30 days. Users are asked to confirm the voice is their own.
- **Containers:** non-root backend, read-only filesystem, all capabilities dropped, `no-new-privileges`, memory and PID limits.

Not covered: accounts, payments, and moderation of what users sing. Rights to the catalog songs are a licensing question for the operator.

## API

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/config` | Turnstile site key and limits; issues the session cookie |
| GET | `/api/songs` | Catalog |
| GET | `/api/jobs` | This session's covers (latest 20) |
| POST | `/api/jobs?song_id=<id>` | Raw audio body. Headers: `X-Cover-Studio: 1`, `X-Voice-Consent: own-voice`, `X-Turnstile-Token`. Returns `202` |
| GET | `/api/jobs/<id>` | Status: `queued`, `dispatched`, `processing` (with `stage`), `completed`, `failed`, `expired` |
| GET | `/api/jobs/<id>/audio[?download=1]` | MP3 with range support |
| DELETE | `/api/jobs/<id>` | Deletes the cover and cancels it if running. Needs `X-Cover-Studio: 1` |
| GET/POST/PUT | `/internal/jobs/<id>/reference`, `/progress`, `/result` | Worker only, `Authorization: Bearer <job token>` |

Errors are JSON `{"error": "<message for the user>"}`. Rate limits answer `429` with `Retry-After`.

## Pipeline notes

The web app uses the isolated, de-reverbed lead vocal (`--vocal-source lead`, the command-line default). It used the full vocal stem before 2026-12-07. On "Aparibhasit", backing vocals stacked on the lead in the full stem made Seed-VC guess the note, so the converted voice sounded robotic and off-key there (for example at 0:44 and 2:29).

Known limitation: the karaoke separator decides lead or backing mostly by stereo position, so a lead that is double-tracked or spread wide in stereo is classified as backing and dropped. On "Aparibhasit", 45 of 234 sung seconds were lost this way (2:58–3:31, for example), and Seed-VC turned the faint leftovers into a crying sound at about 3:14. `--backing convert` also converts the backing stem to the user's voice, and `--backing keep` keeps the original singer there.

For command-line covers that should include every singer's part, use the full vocal stem:

```bash
.venv/bin/python cover.py --song songs/what_makes_you_beautiful.wav --voice what-ref.wav --vocal-source full --reverb 0
```

The same separator problem drops the section after about 27 seconds in this song. Full mode sends the complete vocal stem to the reference voice conversion; it does not isolate each overlapping singer or harmony individually.

`COVER_MODELS_DIR` and `COVER_WORK_DIR` relocate the model weights and the per-song stem cache (the worker image points them at the network volume).
