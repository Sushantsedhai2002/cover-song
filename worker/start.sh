#!/bin/sh
# Point the pipeline at the RunPod network volume, then start the Serverless handler.
set -eu
VOLUME="${COVER_VOLUME:-/runpod-volume}"
export COVER_MODELS_DIR="${COVER_MODELS_DIR:-$VOLUME/models}"
export COVER_WORK_DIR="${COVER_WORK_DIR:-$VOLUME/work}"
export WORKER_SONGS_DIR="${WORKER_SONGS_DIR:-$VOLUME/songs}"
export HF_HOME="${HF_HOME:-$COVER_MODELS_DIR/hf}"
mkdir -p "$VOLUME/seed-vc-checkpoints" "$COVER_WORK_DIR"
ln -sfn "$VOLUME/seed-vc-checkpoints" /app/seed-vc/checkpoints
: "${WORKER_ALLOWED_ORIGINS:?set WORKER_ALLOWED_ORIGINS to the site origin, e.g. https://cover.example.com}"
cd /app
exec python -m worker.handler
