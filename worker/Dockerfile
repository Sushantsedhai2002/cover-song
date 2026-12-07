# RunPod Serverless GPU worker: Seed-VC pipeline (cover.py) + worker/handler.py.
# Build from the repo root:  docker build -f worker/Dockerfile -t <registry>/cover-worker:<tag> .
# Model weights, songs and the per-song stem cache live on a RunPod network volume (see README).
FROM nvidia/cuda:12.8.1-cudnn-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 HF_HUB_DISABLE_XET=1 VC_ENGINE=seedvc
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3.10 python3.10-venv ffmpeg git ca-certificates libsndfile1 \
 && rm -rf /var/lib/apt/lists/* \
 && python3.10 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# Same versions as the working local environment (torch 2.7.1 + CUDA 12.8).
RUN pip install --no-cache-dir torch==2.7.1 torchaudio==2.7.1 torchvision==0.22.1 \
      --index-url https://download.pytorch.org/whl/cu128
COPY worker/requirements.lock.txt /tmp/requirements.lock.txt
RUN pip install --no-cache-dir -r /tmp/requirements.lock.txt

WORKDIR /app
# Seed-VC at the tested commit, with the local patch (fp32 Whisper on CPU, float WAV output).
ARG SEEDVC_COMMIT=51383efd921027683c89e5348211d93ff12ac2a8
COPY worker/seed-vc.patch /tmp/seed-vc.patch
RUN git clone https://github.com/Plachtaa/seed-vc.git seed-vc \
 && git -C seed-vc checkout "$SEEDVC_COMMIT" \
 && git -C seed-vc apply /tmp/seed-vc.patch \
 && rm -rf seed-vc/.git seed-vc/checkpoints

COPY cover.py vc_batch.py ./
COPY worker/__init__.py worker/core.py worker/handler.py worker/
COPY worker/start.sh /app/start.sh
RUN chmod 755 /app/start.sh

CMD ["/app/start.sh"]
