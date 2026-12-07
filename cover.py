#!/usr/bin/env python3
"""
Zero-shot singing cover: re-sing a song (e.g. Sushant KC - "Bardali") in a user's
voice from a ~4-10 s singing sample. Every vocal in the song ends up in the user's voice.

Pipeline
  1. Separate song      -> vocals + instrumental             (BS-RoFormer)
  2. Split vocals       -> lead + backing (doubles/harmonies) (Mel-RoFormer karaoke)
  3. De-reverb both     -> dry lead, dry backing              (Mel-RoFormer dereverb)
  4. Convert lead AND backing to the user's timbre             (Seed-VC 44.1 kHz singing, f0-conditioned)
     Each phrase gets its own whole-octave shift (sections move together) so verses,
     choruses and a duet partner's lines all sit in the user's range and stay in tune.
  5. Mix converted vocals (+ light reverb) over the instrumental

Works for Nepali: Seed-VC's content encoder is Whisper (multilingual, includes Nepali);
lyrics/pronunciation come from the original recording, only the timbre is replaced.

Usage
  HF_HUB_DISABLE_XET=1 .venv/bin/python cover.py --song songs/bardali.wav --voice reference.wav
  # Preserve the full vocal input when the karaoke split removes words:
  .venv/bin/python cover.py --song songs/bardali.wav --voice reference.wav --vocal-source full --reverb 0
  # Use SaMoye-SVC instead of Seed-VC for step 4 (or set VC_ENGINE=samoye in the environment or .env):
  .venv/bin/python cover.py --song songs/nidari.wav --voice voices/runtime.wav --engine samoye
"""
import argparse
import glob
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SEEDVC_DIR = os.path.join(ROOT, "seed-vc")
SAMOYE_DIR = os.path.join(ROOT, "samoye-svc", "SaMoye-Model")
SAMOYE_PYTHON = os.path.join(ROOT, "samoye-svc", ".venv", "bin", "python")
ENGINES = ("seedvc", "samoye")
# Overridable so a GPU worker can keep weights and the per-song stem cache on a mounted volume.
MODELS_DIR = os.environ.get("COVER_MODELS_DIR") or os.path.join(ROOT, "models")
WORK_DIR = os.environ.get("COVER_WORK_DIR") or os.path.join(ROOT, "work")

SEP_VOCALS = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
SEP_KARAOKE = "mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt"
SEP_DEREVERB = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"

SR = 44100


def log(msg):
    print(f"[cover] {msg}", flush=True)


def run(cmd, env=None, cwd=None):
    log("$ " + " ".join(cmd))
    subprocess.run(cmd, check=True, env=env, cwd=cwd)


def child_env(device):
    env = dict(os.environ)
    env.setdefault("HF_HOME", os.path.join(MODELS_DIR, "hf"))
    env.setdefault("HF_HUB_DISABLE_XET", "1")      # xet downloads stall on this server
    if device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    return env


def load_dotenv(path=os.path.join(ROOT, ".env")):
    """Minimal KEY=VALUE reader; real environment variables win."""
    if os.path.exists(path):
        for line in open(path):
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def free_gpu_gb():
    try:
        import torch
        if torch.cuda.is_available():
            return torch.cuda.mem_get_info()[0] / 1024**3
    except Exception:
        pass
    return 0.0


# ---------------------------------------------------------------- separation
def _stems_in(outdir):
    stems = {}
    for p in glob.glob(os.path.join(outdir, "*.wav")):
        tags = re.findall(r"\(([^)]+)\)", os.path.basename(p))
        stems[(tags[-1] if tags else os.path.basename(p)).lower().replace(" ", "")] = p
    return stems


def _separate_child(model, inp, outdir):
    """Runs in a subprocess so the device can be chosen via CUDA_VISIBLE_DEVICES."""
    from audio_separator.separator import Separator

    sep = Separator(output_dir=outdir, output_format="WAV",
                    model_file_dir=os.path.join(MODELS_DIR, "separator"))
    sep.load_model(model_filename=model)
    sep.separate(inp)


def separate(model, inp, outdir, device):
    """Cached: re-uses outputs already in outdir."""
    stems = _stems_in(outdir)
    if len(stems) >= 2:
        return stems
    os.makedirs(outdir, exist_ok=True)
    run([sys.executable, os.path.abspath(__file__), "--_sep", model, inp, outdir], env=child_env(device))
    stems = _stems_in(outdir)
    log(f"stems from {model}: {list(stems)}")
    return stems


def pick(stems, *names):
    for n in names:
        if n in stems:
            return stems[n]
    raise KeyError(f"none of {names} in stems {list(stems)}")


def prepare_vocal_tracks(stems, song_dir, device, vocal_source="lead", backing="drop"):
    """Select conversion inputs; full mode avoids losing lyrics in a karaoke split."""
    vocals = pick(stems, "vocals")
    if vocal_source == "full":
        if backing != "drop":
            raise ValueError("full vocals already include backing; use --backing drop")
        # 'dry' is the conversion input. In full mode preserve the original vocal stem,
        # including its ambience, instead of applying two more separation models.
        return {"lead": {"dry": vocals, "wet": vocals}}
    s2 = separate(SEP_KARAOKE, vocals, os.path.join(song_dir, "sep2"), device)
    lead_wet, backing_wet = pick(s2, "vocals"), pick(s2, "instrumental")
    lead_dry = pick(separate(SEP_DEREVERB, lead_wet, os.path.join(song_dir, "sep3"), device),
                    "noreverb", "dry")
    tracks = {"lead": {"dry": lead_dry, "wet": lead_wet}}
    if backing != "drop":
        tracks["backing"] = {"wet": backing_wet}
        if backing == "convert":
            tracks["backing"]["dry"] = pick(
                separate(SEP_DEREVERB, backing_wet, os.path.join(song_dir, "sep4"), device),
                "noreverb", "dry")
    return tracks


# ---------------------------------------------------------------- audio utils
def ffmpeg_to_wav(inp, out, mono=False, extra_af=None):
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", inp, "-ar", str(SR), "-ac", "1" if mono else "2"]
    if extra_af:
        cmd += ["-af", extra_af]
    run(cmd + [out])


def track_f0(path):
    import librosa
    import numpy as np

    y, sr = librosa.load(path, sr=16000, mono=True)
    hop = 320
    f0, voiced, _ = librosa.pyin(y, fmin=65, fmax=1100, sr=sr, frame_length=1024, hop_length=hop)
    return f0, voiced & ~np.isnan(f0), sr / hop


def phrases_of(f0, voiced, fps, threshold_hz, min_gap=0.35):
    """Cut into phrases at silences >= min_gap; flag phrases whose median f0 > threshold."""
    import numpy as np

    active = voiced.copy()
    gap = int(min_gap * fps)
    idx = np.flatnonzero(voiced)
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= gap:
            active[a:b] = True           # bridge consonants / breaths
    edges = np.flatnonzero(np.diff(np.r_[0, active.astype(int), 0]))
    out = []
    for s, e in zip(edges[::2], edges[1::2]):
        v = f0[s:e][voiced[s:e]]
        if len(v):
            med = float(np.median(v))
            out.append((s, e, med, med > threshold_hz))
    return out


def plan_octaves(phrases, ref_hz, default_shift, fps, switch_penalty=3.0, full_weight_s=1.5,
                 candidates=(-24, -12, 0, 12, 24)):
    """Whole-octave shift per phrase, putting each phrase near the user's sung pitch.

    One shift for the whole song fails when verses and choruses sit an octave apart: fitting the
    chorus into the user's range pushes the verses an octave below it (deep, growly, unlike the
    user). Viterbi over phrases: cost = semitones between the shifted phrase median and the
    reference median, plus switch_penalty for each octave change between neighbouring phrases,
    so whole sections move together instead of single phrases flipping. Phrases shorter than
    full_weight_s count proportionally less, so a blip with a mistracked pitch cannot switch."""
    import numpy as np

    if not phrases or not ref_hz:
        return [default_shift] * len(phrases)
    ks = np.array(candidates)
    meds = np.array([med for _, _, med, _ in phrases])
    weight = np.minimum(1.0, np.array([(e - s) / fps for s, e, _, _ in phrases]) / full_weight_s)
    emit = np.abs(12 * np.log2(meds[:, None] / ref_hz) + ks[None, :]) * weight[:, None]
    emit += 0.01 * np.abs(ks - default_shift)[None, :]          # tie-break toward the song-wide shift
    switch = switch_penalty * (ks[:, None] != ks[None, :])
    cost, back = emit[0].copy(), []
    for row in emit[1:]:
        total = cost[:, None] + switch                       # [from, to]
        back.append(total.argmin(0))
        cost = total.min(0) + row
    path = [int(cost.argmin())]
    for b in reversed(back):
        path.append(int(b[path[-1]]))
    return [int(ks[i]) for i in reversed(path)]


def shift_partition(phrases, labels, n_frames, fps, n_samples, default, fade=0.08):
    """Per-sample masks {label: mask} that sum to 1 everywhere. Each gap between phrases is split
    at its midpoint, and changes crossfade over `fade` s there, in silence, not mid-word."""
    import numpy as np
    from scipy.ndimage import uniform_filter1d

    if not phrases:
        return {default: np.ones(n_samples)}
    order = list(dict.fromkeys(labels))
    idx = np.zeros(n_frames, dtype=int)
    for i, ((s, e, _, _), lab) in enumerate(zip(phrases, labels)):
        a = 0 if i == 0 else (phrases[i - 1][1] + s) // 2
        b = n_frames if i == len(phrases) - 1 else (e + phrases[i + 1][0]) // 2
        idx[a:b] = order.index(lab)
    t_samples, t_frames = np.arange(n_samples) / SR, np.arange(n_frames) / fps
    width = max(1, int(round(fade * fps)))
    return {lab: np.interp(t_samples, t_frames,
                           uniform_filter1d((idx == j).astype(float), width, mode="nearest"))
            for j, lab in enumerate(order)}


def describe_sections(phrases, labels, fps):
    fmt = lambda x: f"{int(x // 60)}:{x % 60:04.1f}"
    out, start = [], 0
    for i in range(1, len(labels) + 1):
        if i == len(labels) or labels[i] != labels[start]:
            lab = labels[start]
            tag = "keep original" if lab == "keep" else f"{lab:+d}"
            out.append(f"{fmt(phrases[start][0] / fps)}-{fmt(phrases[i - 1][1] / fps)} {tag}")
            start = i
    return ", ".join(out)


def weighted_median_f0(phrases, want_other):
    import numpy as np

    sel = [(e - s, med) for s, e, med, other in phrases if other == want_other]
    if not sel:
        return None
    w, v = np.array(sel).T
    order = np.argsort(v)
    cw = np.cumsum(w[order])
    return float(v[order][np.searchsorted(cw, cw[-1] / 2)])


def speaker_similarity(mono_path, phrases, fps):
    """Cosine similarity (CAM++ speaker embeddings) between the main and the 'other' phrases.
    High (> ~0.65) means the high-pitched phrases are the same singer, not a duet partner."""
    import glob as _glob
    import librosa
    import numpy as np
    import torch
    import torchaudio.compliance.kaldi as kaldi

    sys.path.insert(0, SEEDVC_DIR)
    from modules.campplus.DTDNN import CAMPPlus

    ckpt = (_glob.glob(os.path.join(SEEDVC_DIR, "checkpoints", "**", "campplus_cn_common.bin"), recursive=True)
            or [os.path.join(SEEDVC_DIR, "campplus_cn_common.bin")])[0]
    model = CAMPPlus(feat_dim=80, embedding_size=192)
    model.load_state_dict(torch.load(ckpt, map_location="cpu"))
    model.eval()
    y, _ = librosa.load(mono_path, sr=16000, mono=True)
    hop = 16000 / fps

    def emb(sel):
        parts = [y[int(s * hop):int(e * hop)] for s, e, _, o in phrases if o == sel]
        f = kaldi.fbank(torch.tensor(np.concatenate(parts))[None], num_mel_bins=80, dither=0,
                        sample_frequency=16000)
        with torch.no_grad():
            e = model((f - f.mean(0, keepdim=True))[None])[0]
        return e / e.norm()

    return float(emb(False) @ emb(True))


def envelope_gain_db(x, ref, gate_src, win=1.5, hop=0.05, smooth=1.0, gate_db=35.0, max_boost_db=12.0):
    """Per-sample gain (dB) that makes the short-term loudness of x follow ref.
    Measured only where the source vocals gate_src are sung (within gate_db of their loudest
    frame). Lead-free stretches get 0 dB, so converter noise there is never boosted; the
    gain is smoothed over ~1 s so phrase edges are not pumped. Clipped to [-12, max_boost_db]."""
    import numpy as np

    def env_db(a):
        p = np.mean(a ** 2, axis=0)
        h = int(hop * SR)
        frames = p[: len(p) // h * h].reshape(-1, h).mean(1)
        k = max(1, int(win / hop))
        return 10 * np.log10(np.convolve(frames, np.ones(k) / k, mode="same") + 1e-12)

    ex, er, eg = env_db(x), env_db(ref), env_db(gate_src)
    m = min(len(ex), len(er), len(eg))
    ex, er, eg = ex[:m], er[:m], eg[:m]
    active = eg > eg.max() - gate_db
    if active.sum() < 2:
        return np.zeros(x.shape[1])
    t = np.arange(m)
    g = np.where(active, np.clip(er - ex, -12.0, max_boost_db), 0.0)
    k = max(1, int(smooth / hop))
    g = np.convolve(np.pad(g, (k, k), mode="edge"), np.ones(k) / k, mode="same")[k:-k]
    return np.interp(np.arange(x.shape[1]), (t + 0.5) * hop * SR, g)


def finish_vocals(dry_vocals, level_ref, gate_src, run_dir, *, reverb=0.25,
                  level_match="envelope", max_boost_db=12.0, vocal_gain_db=0.0):
    """Apply effects first, then match the vocal level that actually enters the mix."""
    import numpy as np
    import soundfile as sf

    dry_path = os.path.join(run_dir, "vocals_dry.wav")
    # Keep intermediate headroom: PCM WAV would clip peaks before the final mix limiter.
    sf.write(dry_path, dry_vocals.T, SR, subtype="FLOAT")
    vocals = dry_vocals.copy()
    wet_path = os.path.join(run_dir, "vocals_reverb.wav")
    if reverb > 0:
        d = reverb
        run(["ffmpeg", "-loglevel", "error", "-y", "-i", dry_path, "-af",
             f"aecho=0.9:{0.9 - 0.3 * d:.2f}:43|71|113:{0.35 * d:.2f}|{0.25 * d:.2f}|{0.15 * d:.2f}",
             "-ar", str(SR), "-c:a", "pcm_f32le", wet_path])
        wet, _ = sf.read(wet_path, dtype="float32", always_2d=True)
        vocals = wet.T[:, :dry_vocals.shape[1]]

    if level_match == "envelope":
        g_db = envelope_gain_db(vocals, level_ref, gate_src, max_boost_db=max_boost_db)
        log(f"post-effects level match vs original vocals: gain median {np.median(g_db):+.1f} dB, "
            f"p10..p90 {np.percentile(g_db, 10):+.1f}..{np.percentile(g_db, 90):+.1f} dB")
        vocals *= 10 ** (g_db / 20)
    elif reverb > 0:
        # Global mode retains the dry lead's overall level, including backing gain settings.
        rms = lambda a: float(np.sqrt(np.mean(a ** 2)))
        vocals *= rms(dry_vocals) / max(rms(vocals), 1e-12)
    vocals *= 10 ** (vocal_gain_db / 20)
    if reverb > 0:
        sf.write(wet_path, vocals.T, SR, subtype="FLOAT")
    return vocals


def octave_shift(src_hz, ref_hz):
    """Only whole octaves keep the voice in tune with the untouched instrumental."""
    if not src_hz or not ref_hz:
        return 0
    return int(12 * round(math.log2(ref_hz / src_hz)))


def median_f0(path):
    import numpy as np
    f0, voiced, _ = track_f0(path)
    return float(np.median(f0[voiced])) if voiced.sum() > 10 else None


def singing_stats(path):
    """(mean voiced-run length in s, median frame-to-frame pitch change in semitones).
    Singing holds notes (runs ~1 s, pitch steady ~0.2 st); read speech is choppy
    (runs ~0.3-0.4 s) and glides constantly (~0.4-0.5 st)."""
    import numpy as np
    f0, voiced, fps = track_f0(path)
    edges = np.flatnonzero(np.diff(np.r_[0, voiced.astype(int), 0]))
    runs = (edges[1::2] - edges[::2]) / fps
    st = 12 * np.log2(f0[voiced])
    jitter = float(np.median(np.abs(np.diff(st)))) if len(st) > 2 else 0.0
    return (float(runs.mean()) if len(runs) else 0.0), jitter


def pitch_shift_file(inp, out, semitones):
    import librosa
    import soundfile as sf

    y, sr = librosa.load(inp, sr=None, mono=False)
    y = librosa.effects.pitch_shift(y, sr=sr, n_steps=semitones, res_type="soxr_hq")
    sf.write(out, y.T if y.ndim > 1 else y, sr)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--song", required=True, help="original song (mp3/wav/...)")
    ap.add_argument("--voice", required=True, help="user's singing sample, >=4 s (10-20 s is better)")
    ap.add_argument("--run-dir", help="isolated directory for this run's intermediate files")
    ap.add_argument("--out", help="output path (.wav or .mp3). Default: output/<song>__<voice>.mp3 "
                    "(with __full suffix for --vocal-source full)")
    ap.add_argument("--octave", default="auto",
                    help="'auto': whole-octave shift chosen per phrase, so each section sits in the "
                         "user's range; 'song': one shift for the whole song (main singer) plus one for a "
                         "duet partner; or a multiple of 12 for the main singer")
    ap.add_argument("--switch-penalty", type=float, default=3.0,
                    help="with --octave auto: semitones of pitch mismatch tolerated before the shift "
                         "changes between neighbouring phrases (higher = fewer octave changes)")
    ap.add_argument("--transpose", type=int, default=0,
                    help="extra key change in semitones; the instrumental is shifted too (karaoke-style)")
    ap.add_argument("--steps", type=int, default=30, help="diffusion steps (quality vs speed; 30-50)")
    ap.add_argument("--cfg", type=float, default=0.7, help="Seed-VC inference cfg rate")
    ap.add_argument("--vocal-source", choices=["lead", "full"], default="lead",
                    help="lead: isolate and de-reverb the lead (default); full: convert the full "
                         "vocal stem, preserving words that the lead/backing split may remove. "
                         "Full mode includes harmonies; use --backing drop and consider --reverb 0")
    ap.add_argument("--backing", choices=["drop", "convert", "keep"], default="drop",
                    help="backing/harmony vocals: drop (default; only the user's voice remains), convert to "
                         "the user's voice (fuller chorus, but stacked harmonies keep some original timbre), "
                         "or keep the original")
    ap.add_argument("--backing-gain-db", type=float, default=-6.0,
                    help="level of converted backing relative to the original backing (with --backing convert)")
    ap.add_argument("--duet", choices=["convert", "keep"], default="convert",
                    help="other (higher) singer's phrases: convert to user's voice with their own octave "
                         "shift (default), or keep the original singer")
    ap.add_argument("--duet-threshold", type=float, default=230.0,
                    help="phrase median f0 (Hz) above which a phrase belongs to the other singer")
    ap.add_argument("--same-singer-sim", type=float, default=0.65,
                    help="speaker similarity above which high phrases are treated as the main singer")
    ap.add_argument("--reverb", type=float, default=0.25, help="reverb amount on new vocals (0 = dry)")
    ap.add_argument("--vocal-gain-db", type=float, default=0.0)
    ap.add_argument("--level-match", choices=["envelope", "global"], default="envelope",
                    help="envelope (default): new vocals follow the original vocal level over time; "
                         "global: one overall gain, matched to the separated lead")
    ap.add_argument("--max-boost-db", type=float, default=12.0,
                    help="limit on how far --level-match envelope may raise a section")
    ap.add_argument("--sep-device", choices=["auto", "cuda", "cpu"], default="auto")
    ap.add_argument("--vc-device", choices=["auto", "cuda", "cpu"], default="auto")
    load_dotenv()
    ap.add_argument("--engine", choices=ENGINES, default=os.environ.get("VC_ENGINE", "seedvc"),
                    help="voice-conversion model for step 4 (default: $VC_ENGINE or seedvc)")
    args = ap.parse_args()
    if args.vocal_source == "full" and args.backing != "drop":
        ap.error("--vocal-source full already includes backing vocals; use --backing drop")

    import numpy as np
    import soundfile as sf
    import librosa

    free = free_gpu_gb()
    sep_dev = args.sep_device if args.sep_device != "auto" else ("cuda" if free >= 5 else "cpu")
    vc_dev = args.vc_device if args.vc_device != "auto" else ("cuda" if free >= 2 else "cpu")
    log(f"free GPU memory {free:.1f} GB -> separation on {sep_dev}, conversion on {vc_dev}")

    song_name = os.path.splitext(os.path.basename(args.song))[0]
    voice_name = os.path.splitext(os.path.basename(args.voice))[0]
    run_name = voice_name + ("__full" if args.vocal_source == "full" else "") + \
        ("" if args.engine == "seedvc" else f"__{args.engine}")
    with open(args.song, "rb") as f:
        song_id = f"{song_name}_{hashlib.sha1(f.read()).hexdigest()[:8]}"
    song_dir = os.path.join(WORK_DIR, song_id)          # cached per song: reused for every user
    run_dir = args.run_dir or os.path.join(song_dir, "runs", run_name)
    os.makedirs(run_dir, exist_ok=True)

    # 1-3. stems (each stage cached on disk)
    song_wav = os.path.join(song_dir, "song.wav")
    if not os.path.exists(song_wav):
        ffmpeg_to_wav(args.song, song_wav)
    s1 = separate(SEP_VOCALS, song_wav, os.path.join(song_dir, "sep1"), sep_dev)
    instrumental = pick(s1, "instrumental")
    tracks = prepare_vocal_tracks(s1, song_dir, sep_dev, args.vocal_source, args.backing)
    lead_wet = tracks["lead"]["wet"]

    # user's voice: mono, high-pass, trim silences, loudness-normalise
    ref = os.path.join(run_dir, "ref.wav")
    ffmpeg_to_wav(args.voice, ref, mono=True, extra_af=(
        "highpass=f=70,"
        "silenceremove=start_periods=1:start_threshold=-45dB:"
        "stop_periods=-1:stop_threshold=-45dB:stop_duration=0.4,"
        "loudnorm=I=-18:TP=-2"))
    ref_dur = sf.info(ref).duration
    ref_hz = median_f0(ref)
    log(f"reference: {ref_dur:.1f} s of singing, median f0 {ref_hz and round(ref_hz)} Hz")
    if ref_dur < 3:
        log("WARNING: reference < 3 s of actual singing; timbre similarity will be weak")
    run_s, jitter = singing_stats(ref)
    if run_s < 0.6 and jitter > 0.3:
        log(f"WARNING: reference sounds like SPEECH, not singing (avg note {run_s:.2f} s, pitch wobble "
            f"{jitter:.2f} st). Seed-VC copies the reference's delivery, so a spoken sample gives a poor "
            f"cover. Ask the user to sing ~10-20 s (a line of the song, or a held 'aaa' scale).")

    # 4. analyse each vocal track, plan Seed-VC jobs
    n = sf.info(instrumental).frames
    jobs, plan = [], {}
    main_shift = other_shift = None
    lead_is_duet = None
    for name, t in tracks.items():
        if "dry" not in t:
            continue
        source_suffix = "_full" if args.vocal_source == "full" else ""
        mono = os.path.join(song_dir, f"{name}{source_suffix}_mono.wav")
        if not os.path.exists(mono):
            ffmpeg_to_wav(t["dry"], mono, mono=True)
        f0, voiced, fps = track_f0(mono)
        ph = phrases_of(f0, voiced, fps, args.duet_threshold)
        if name == "lead" and any(o for *_, o in ph) and not all(o for *_, o in ph):
            sim = speaker_similarity(mono, ph, fps)
            if sim > args.same_singer_sim:
                log(f"high phrases are the same singer (speaker similarity {sim:.2f} > "
                    f"{args.same_singer_sim}); not a duet")
                ph = [(s, e, med, False) for s, e, med, _ in ph]
            else:
                log(f"high phrases are a different singer (speaker similarity {sim:.2f}); duet mode")
        elif name != "lead" and lead_is_duet is False:
            ph = [(s, e, med, False) for s, e, med, _ in ph]
        if name == "lead":
            lead_is_duet = any(o for *_, o in ph)
            main_hz, other_hz = weighted_median_f0(ph, False), weighted_median_f0(ph, True)
            fixed = args.octave not in ("auto", "song")
            main_shift = int(args.octave) if fixed else octave_shift(main_hz, ref_hz)
            assert main_shift % 12 == 0, "--octave must be a multiple of 12; use --transpose for other keys"
            other_shift = octave_shift(other_hz, ref_hz) if other_hz else main_shift
            log(f"main singer {main_hz and round(main_hz)} Hz -> shift {main_shift:+d}; "
                f"other singer {other_hz and round(other_hz)} Hz -> shift {other_shift:+d}")
            fmt = lambda x: f"{int(x // 60)}:{x % 60:04.1f}"
            others = [(s / fps, e / fps) for s, e, _, o in ph if o]
            if others:
                log(f"duet phrases ({args.duet}): " + ", ".join(f"{fmt(a)}-{fmt(b)}" for a, b in others))
        keep_other = args.duet == "keep" and any(o for *_, o in ph)
        if args.octave == "auto":
            shifts = plan_octaves(ph, ref_hz, main_shift, fps, args.switch_penalty)
        else:
            shifts = [other_shift if o else main_shift for *_, o in ph]
        labels = ["keep" if o and keep_other else k for (*_, o), k in zip(ph, shifts)]
        if ph:
            log(f"{name} octave plan: " + describe_sections(ph, labels, fps))
        masks = shift_partition(ph, labels, len(f0), fps, n, default=main_shift)
        plan[name] = {"masks": masks, "dirs": {}}
        for shift in sorted(k for k in masks if k != "keep"):
            out_dir = os.path.join(run_dir, "vc", f"{name}_shift{shift:+d}")
            job = {"source": mono, "target": ref, "output_dir": out_dir,
                   "semitones": shift + args.transpose, "steps": args.steps, "cfg": args.cfg,
                   "ref_sha1": hashlib.sha1(open(ref, "rb").read()).hexdigest()}
            if args.engine != "seedvc":     # keeps existing Seed-VC cache stamps valid
                job["engine"] = args.engine
            plan[name]["dirs"][shift] = out_dir
            stamp = os.path.join(out_dir, "job.json")
            if glob.glob(os.path.join(out_dir, "*.wav")) and os.path.exists(stamp) and json.load(open(stamp)) == job:
                log(f"re-using cached conversion {name} shift {shift:+d}")
                continue
            shutil.rmtree(out_dir, ignore_errors=True)
            jobs.append(job)

    if jobs:
        jobs_file = os.path.join(run_dir, "vc_jobs.json")
        json.dump(jobs, open(jobs_file, "w"), indent=2)
        if args.engine == "samoye":
            run([SAMOYE_PYTHON, os.path.join(ROOT, "samoye_batch.py"), jobs_file],
                env=child_env(vc_dev), cwd=SAMOYE_DIR)
        else:
            run([sys.executable, os.path.join(ROOT, "vc_batch.py"), jobs_file],
                env=child_env(vc_dev), cwd=SEEDVC_DIR)
        for job in jobs:
            json.dump(job, open(os.path.join(job["output_dir"], "job.json"), "w"))

    # 5. mix
    def load_st(p):
        y, _ = librosa.load(p, sr=SR, mono=False)
        y = np.stack([y, y]) if y.ndim == 1 else y
        return np.pad(y, ((0, 0), (0, max(0, n - y.shape[1]))))[:, :n]

    def vc_out(d):
        return load_st(glob.glob(os.path.join(d, "*.wav"))[0])

    rms = lambda a: float(np.sqrt(np.mean(a ** 2)) + 1e-9)
    dry_vocals = np.zeros((2, n))
    orig_keep = np.zeros((2, n))
    for name, p in plan.items():
        target_level = rms(load_st(tracks[name]["dry"]))
        if name == "backing":
            target_level *= 10 ** (args.backing_gain_db / 20)
        for shift, d in p["dirs"].items():
            conv = vc_out(d)
            dry_vocals += conv * (target_level / rms(conv)) * p["masks"][shift]
        if "keep" in p["masks"]:
            orig_keep += load_st(tracks[name]["wet"]) * p["masks"]["keep"]
    if args.backing == "keep":
        orig_keep += load_st(tracks["backing"]["wet"])

    # Match the full original vocals to compensate for dropped harmonies, after effects
    # so reverb's output gain cannot undo the correction. Kept backing is mixed separately.
    level_ref = pick(s1, "vocals") if args.backing != "keep" else lead_wet
    gate_src = sum(load_st(tracks[k]["dry"]) for k in plan)
    vocals = finish_vocals(
        dry_vocals, load_st(level_ref), gate_src, run_dir,
        reverb=args.reverb, level_match=args.level_match,
        max_boost_db=args.max_boost_db, vocal_gain_db=args.vocal_gain_db)

    inst_path = instrumental
    if args.transpose:
        inst_path = os.path.join(run_dir, "instrumental_shifted.wav")
        pitch_shift_file(instrumental, inst_path, args.transpose)
        if orig_keep.any():
            log("WARNING: --transpose with kept original vocals; those parts are not transposed")
    mix = load_st(inst_path) + vocals + orig_keep
    peak = np.max(np.abs(mix))
    if peak > 0.89:
        mix *= 0.89 / peak

    out = args.out or os.path.join(ROOT, "output", f"{song_name}__{run_name}.mp3")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    mix_wav = os.path.join(run_dir, "mix.wav")
    sf.write(mix_wav, mix.T, SR)
    sf.write(os.path.join(run_dir, "vocals_only.wav"), (vocals + orig_keep).T, SR, subtype="FLOAT")
    if out.lower().endswith(".wav"):
        shutil.copy(mix_wav, out)
    else:
        run(["ffmpeg", "-loglevel", "error", "-y", "-i", mix_wav, "-b:a", "320k", out])
    log(f"done -> {out}")
    log(f"vocals only -> {os.path.join(run_dir, 'vocals_only.wav')}")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--_sep":
        _separate_child(*sys.argv[2:])
    else:
        main()
