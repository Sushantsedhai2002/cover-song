# Local Cover Studio

Choose a song, record ten seconds (or choose an audio file), and generate a cover using the existing Seed-VC pipeline. No login, cloud storage, voice verification, or singing-quality gate.

## Start

On this Linux machine, from the project root, using the existing Python environment with the audio pipeline dependencies installed:

```bash
.venv/bin/python -m backend.server
```

Open **http://127.0.0.1:8000** in a browser on this computer. The same server serves both the frontend and API. There is no Node build, Redis, database service, or additional Python web dependency to install.

For a different port:

```bash
.venv/bin/python -m backend.server --port 8080
```

The pipeline still needs FFmpeg on PATH, the existing `seed-vc/` checkout, model files, and its Python dependencies. It uses the GPU when available. The app itself stays local; the underlying model libraries may download missing weights on first use. Preload the weights if running offline.

## Use

1. Place songs in `songs/` and reload the page. Supported extensions: WAV, MP3, FLAC, M4A, OGG, Opus, WebM, AAC.
2. Select a song. Record up to ten seconds, stop early if desired, or choose an audio file.
3. Press **Create my cover**. Listen to or download the result when processing finishes.

Audio files may be up to 32 MiB; the first 30 seconds are used as the voice reference. There are no checks for voice identity, singing skill, pitch quality, or minimum singing duration. Unreadable files fail with a retry message. The existing pipeline may log quality warnings, but these do not gate submission.

Jobs run one at a time, with at most four unfinished uploads/jobs. Only one server instance may use the data directory at a time, even on different ports. Processing can take several minutes. Closing the browser does not cancel a job; reopening the app shows recent sessions. Stop the server with Ctrl+C. Interrupted jobs become failed and can be resubmitted.

The web app uses full vocals and no added reverb (`--vocal-source full --reverb 0`) to avoid losing lyrics in an additional lead/backing separation. The command-line defaults remain unchanged.

## Layout and data

```text
frontend/             Browser UI: HTML, CSS, JavaScript
backend/server.py     Local HTTP API, persistent job records, one worker
backend/test_server.py  HTTP and worker integration tests
backend/data/<id>/    Recording, normalized reference, job.json, pipeline.log,
                     cover.mp3, and isolated work/ files (ignored by Git)
cover.py             Existing conversion pipeline, with optional --run-dir
work/                Reusable song separation cache (ignored by Git)
songs/               Local song catalog (ignored by Git)
```

Recordings and generated audio remain on disk until you remove them. With the server stopped, delete an individual `backend/data/<id>/` folder to remove that session, or remove `backend/data/` to clear all sessions. Song caches in `work/` are separate.

## Local security boundary

- The server binds only to IPv4 loopback, with no option to expose it to the LAN. Use the `127.0.0.1` URL if your system resolves `localhost` only to IPv6.
- Host checks reject DNS rebinding. Exact-origin and Fetch Metadata checks reject other websites; mutations require a custom header and CORS is disabled.
- Only explicit frontend files, job metadata, and finished audio are served. Uploaded filenames and arbitrary filesystem paths are never accepted by the API.
- Server-generated job IDs isolate recordings, intermediates, and outputs. Subprocesses use argument lists, not shell commands. The audio decoder allows a fixed set of containers and local protocols, excludes playlist demuxers, and limits reference duration.
- Uploads have size and socket time limits. Decoding has a one-minute timeout; conversion has a one-hour timeout. Shutdown terminates the active subprocess group, including pipeline children.
- New job directories are owner-only. The launcher sets an owner-only file creation mask. Browser assets use a restrictive content policy and no external scripts, fonts, or analytics.

This is a local single-user tool. Other processes running on this computer can access the loopback API; the app does not authenticate or sandbox them. Do not put this standard-library development server behind a public proxy or expose it using a tunnel.

## API

| Method | Path | Response |
| --- | --- | --- |
| GET | `/api/songs` | Local catalog with opaque song IDs |
| POST | `/api/jobs?song_id=<id>` | Raw audio body; `202` with job ID |
| GET | `/api/jobs` | Up to 50 recent sessions |
| GET | `/api/jobs/<id>` | Status, error, and result URL when complete |
| GET | `/api/jobs/<id>/audio` | Generated MP3 with byte-range support |

POST requests require `X-Cover-Request: 1` and Content-Length. There is no multipart upload or client-selected output path. Job status is `uploading`, `queued`, `processing`, `completed`, or `failed`.

## Checks

```bash
.venv/bin/python -m unittest backend.test_server test_cover
node --check frontend/app.js
```

Backend tests use real local HTTP requests, FFmpeg decoding, and a small substitute conversion script to exercise the job lifecycle without loading GPU models. They do not measure generated singing quality.
