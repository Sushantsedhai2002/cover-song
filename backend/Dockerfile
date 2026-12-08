# Backend API. Build from the repo root: docker build -f backend/Dockerfile .
FROM python:3.12-slim

# Noto fonts: share videos draw Latin and Devanagari text with libass. The font cache is built
# here because the container's filesystem is read-only at runtime.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core fontconfig \
 && fc-cache -f \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home-dir /app app \
 && mkdir -p /data && chown app /data

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/__init__.py backend/audio.py backend/catalog.py backend/config.py backend/db.py \
     backend/dispatch.py backend/jobs.py backend/main.py backend/security.py backend/sharevideo.py \
     backend/turnstile.py backend/voicecheck.py backend/
# Includes catalog/guides/ (tools/make_guides.py) and catalog/lyrics/ when present.
COPY catalog catalog

USER app
VOLUME /data
ENV APP_ENV=production DATA_DIR=/data TRUST_PROXY=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
# Exactly one process: the job scheduler and quota lock live in it.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--no-server-header", "--timeout-graceful-shutdown", "20"]
