#!/usr/bin/env python3
"""Run several Seed-VC singing conversions while loading the models only once.

Usage (cwd must be the seed-vc directory):
    python ../vc_batch.py jobs.json
jobs.json: [{"source": ..., "target": ..., "output_dir": ..., "semitones": 0,
             optional "checkpoint"/"config" for a fine-tuned model}, ...]
"""
import json
import os
import sys
from argparse import Namespace

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
sys.path.insert(0, os.getcwd())
import inference  # noqa: E402  (seed-vc/inference.py)

_orig_load = inference.load_models
_cache = {}


def _cached_load(args):
    key = (args.checkpoint, args.config)
    if key not in _cache:
        _cache.clear()  # one model in GPU memory at a time
        _cache[key] = _orig_load(args)
    return _cache[key]


inference.load_models = _cached_load

jobs = json.load(open(sys.argv[1]))
for i, job in enumerate(jobs, 1):
    print(f"[vc_batch] job {i}/{len(jobs)}: {os.path.basename(job['source'])} "
          f"shift {job.get('semitones', 0):+d}", flush=True)
    args = Namespace(
        source=job["source"], target=job["target"], output=job["output_dir"],
        diffusion_steps=job.get("steps", 30), length_adjust=1.0,
        inference_cfg_rate=job.get("cfg", 0.7), f0_condition=True, auto_f0_adjust=False,
        semi_tone_shift=job.get("semitones", 0), checkpoint=job.get("checkpoint"), config=job.get("config"),
        fp16=inference.device.type == "cuda")
    if "seed" in job:
        # Loading weights constructs modules and consumes random numbers. Seed afterward
        # so a cached model and a freshly loaded model produce comparable trials.
        inference.load_models(args)
        inference.torch.manual_seed(job["seed"])
        inference.np.random.seed(job["seed"])
        inference.random.seed(job["seed"])
    inference.main(args)
