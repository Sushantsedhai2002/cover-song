#!/usr/bin/env python3
"""Run SaMoye-SVC conversions for cover.py's jobs file (same format as vc_batch.py).

Usage (interpreter samoye-svc/.venv/bin/python, cwd samoye-svc/SaMoye-Model):
    python ../../samoye_batch.py jobs.json
Each job: source, target (speaker reference), output_dir, semitones. Steps/cfg are
Seed-VC settings and are ignored. Whisper PPG, HuBERT units and CREPE f0 are computed
once per source and shared by all of its jobs (they differ only in pitch shift).
"""
import gc
import json
import os
import sys

import librosa
import numpy as np
import soundfile as sf
import torch

sys.path.insert(0, os.getcwd())
from omegaconf import OmegaConf  # noqa: E402
from feature_retrieval import DummyRetrieval  # noqa: E402
from svc_inference import load_svc_model, svc_infer  # noqa: E402
from vits.models import SynthesizerInfer  # noqa: E402

CONFIG = "configs/sovits_spk_1700h.yaml"
CHECKPOINT = "sovits_spk_1700h_0020.pt"
MAX_REF_S = 15.0   # the speaker encoder only needs a short sample

device = "cuda" if torch.cuda.is_available() else "cpu"


def free():
    gc.collect()
    if device == "cuda":
        torch.cuda.empty_cache()


def features(source, feat_dir):
    """Whisper PPG, HuBERT units and f0 (float Hz, 10 ms hop) for one source wav, cached."""
    os.makedirs(feat_dir, exist_ok=True)
    base = os.path.join(feat_dir, os.path.splitext(os.path.basename(source))[0])
    paths = {k: f"{base}.{k}.npy" for k in ("ppg", "vec", "pit")}
    stale = lambda p: not os.path.exists(p) or os.path.getmtime(p) < os.path.getmtime(source)
    if stale(paths["ppg"]):
        from whisper_svc.inference import load_model, pred_ppg
        print(f"[samoye_batch] whisper PPG: {source}", flush=True)
        model = load_model(os.path.join("whisper_pretrain", "large-v2.pt"), device)
        pred_ppg(model, source, paths["ppg"], device)
        del model
        free()
    if stale(paths["vec"]):
        from hubert.inference import load_model, pred_vec
        print(f"[samoye_batch] hubert units: {source}", flush=True)
        model = load_model(os.path.join("hubert_pretrain", "hubert-soft-0d54a1f4.pt"), device)
        pred_vec(model, source, paths["vec"], device)
        del model
        free()
    if stale(paths["pit"]):
        from pitch.inference import compute_f0_sing
        print(f"[samoye_batch] crepe f0: {source}", flush=True)
        # Upstream rounds f0 to whole Hz in a CSV; keep float precision instead.
        np.save(paths["pit"], np.asarray(compute_f0_sing(source, device), dtype=np.float32))
        free()
    return {k: np.load(p) for k, p in paths.items()}


def short_reference(target, out_path):
    y, sr = librosa.load(target, sr=None, mono=True)
    sf.write(out_path, y[: int(MAX_REF_S * sr)], sr)
    return out_path


def main(jobs_file):
    jobs = json.load(open(jobs_file))
    feat_dir = os.path.join(os.path.dirname(os.path.abspath(jobs_file)), "samoye_features")
    feats = {src: features(src, feat_dir) for src in dict.fromkeys(j["source"] for j in jobs)}

    hp = OmegaConf.load(CONFIG)
    model = SynthesizerInfer(hp.data.filter_length // 2 + 1,
                             hp.data.segment_size // hp.data.hop_length, hp)
    load_svc_model(CHECKPOINT, model)
    model.eval().to(device)
    retrieval = DummyRetrieval()

    for i, job in enumerate(jobs, 1):
        semis = job.get("semitones", 0)
        print(f"[samoye_batch] job {i}/{len(jobs)}: {os.path.basename(job['source'])} "
              f"shift {semis:+d}", flush=True)
        f = feats[job["source"]]
        ppg = torch.FloatTensor(np.repeat(f["ppg"], 2, 0))   # 320-sample hop -> 160
        vec = torch.FloatTensor(np.repeat(f["vec"], 2, 0))
        pit = torch.FloatTensor(f["pit"] * 2 ** (semis / 12))  # unvoiced frames stay 0
        os.makedirs(job["output_dir"], exist_ok=True)
        ref = short_reference(job["target"], os.path.join(job["output_dir"], "_speaker_ref.wav"))
        audio = svc_infer(model, retrieval, [ref], pit, ppg, vec, hp, device)
        os.remove(ref)
        name = os.path.splitext(os.path.basename(job["source"]))[0]
        sf.write(os.path.join(job["output_dir"], f"samoye_{name}_{semis:+d}.wav"),
                 audio.astype(np.float32), hp.data.sampling_rate, subtype="FLOAT")
    if os.path.exists("svc_out_pit.wav"):   # debug file svc_infer writes to cwd
        os.remove("svc_out_pit.wav")


if __name__ == "__main__":
    main(sys.argv[1])
