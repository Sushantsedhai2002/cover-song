#!/usr/bin/env python3
"""Make the sing-along guide clips for every catalog song.

For each song this picks a 12-20 s stretch where the isolated lead vocal is clearest and
starts and ends between phrases, then writes to catalog/guides/:
    <id>.json          {"start": s, "seconds": s, "source": "auto"|"manual", "voiced": 0..1}
    <id>-vocal.mp3     the original mix (users listen to learn the part)
    <id>-karaoke.mp3   the music without vocals (users sing along on headphones)

The clearest lead is also where Seed-VC converts best, and users sing the part in the same
range the cover needs. To pin a section by hand, set "guide_start" (and optionally
"guide_seconds") on the song in catalog/songs.json and run this again.

Needs the per-song stem cache that cover.py builds (work/<id>_*/sep1 and sep3): run one
cover of a song first. Run from the repo root with the ML environment:
    .venv/bin/python tools/make_guides.py [song_id ...]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.catalog import SONG_FILE, SONG_ID  # noqa: E402
from backend.voicecheck import HOP_SECONDS, read_wav, smooth_voicing, track_pitch  # noqa: E402

TARGET_SECONDS = 15.0
MIN_SECONDS, MAX_SECONDS = 12.0, 20.0
LEAD_IN = 0.5  # seconds of music before the first sung note
MIN_GAP = 0.25  # an unvoiced stretch at least this long separates phrases
SKIP_INTRO = 5.0
BITRATE = "96k"


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def song_cache(song_id: str) -> Path:
    dirs = sorted(p for p in (ROOT / "work").glob(f"{song_id}_*") if p.is_dir() and p.name[len(song_id) + 1:].isalnum())
    if not dirs:
        raise FileNotFoundError(f"no stem cache work/{song_id}_*: make one cover of this song first")
    return dirs[0]


def one(folder: Path, pattern: str) -> Path:
    matches = sorted(folder.glob(pattern))
    if not matches:
        raise FileNotFoundError(f"{folder}/{pattern} not found")
    return matches[0]


def lead_voicing(lead: Path) -> np.ndarray:
    with tempfile.TemporaryDirectory() as tmp:
        mono = Path(tmp) / "lead.wav"
        ffmpeg("-i", str(lead), "-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le", str(mono))
        y, rate = read_wav(mono)
    _, pitched = track_pitch(y, rate)
    return smooth_voicing(pitched)


def pick_window(voiced: np.ndarray) -> tuple[float, float, float]:
    """(start, seconds, voiced fraction) of the best phrase-aligned window."""
    fps = 1 / HOP_SECONDS
    padded = np.r_[0, voiced.astype(int), 0]
    edges = np.flatnonzero(np.diff(padded))
    runs = edges.reshape(-1, 2) / fps  # (start, end) of each voiced run, seconds
    # Phrase onsets: runs after a real pause. Phrase ends: runs followed by one.
    onsets = [s for i, (s, _) in enumerate(runs) if i == 0 or s - runs[i - 1][1] >= MIN_GAP]
    ends = [e for i, (_, e) in enumerate(runs) if i == len(runs) - 1 or runs[i + 1][0] - e >= MIN_GAP]
    total = len(voiced) / fps
    best = None
    for onset in onsets:
        start = max(0.0, onset - LEAD_IN)
        if start < SKIP_INTRO and onset < total - 60:
            continue  # intros are often spoken or ad-libbed
        options = [e for e in ends if MIN_SECONDS <= e + 0.4 - start <= MAX_SECONDS]
        if not options:
            continue
        end = min(options, key=lambda e: abs(e + 0.4 - start - TARGET_SECONDS)) + 0.4
        a, b = int(start * fps), int(min(end, total) * fps)
        fraction = float(voiced[a:b].mean()) if b > a else 0.0
        # Prefer lots of clear singing; break near-ties toward the target length.
        score = fraction - 0.01 * abs(end - start - TARGET_SECONDS)
        if best is None or score > best[0]:
            best = (score, start, end - start, fraction)
    if best is None:
        raise RuntimeError("no phrase-aligned window found")
    return round(best[1], 2), round(best[2], 2), round(best[3], 3)


def cut(source: Path, start: float, seconds: float, target: Path) -> None:
    fade_out = max(0.0, seconds - 0.8)
    ffmpeg("-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", str(source),
           "-af", f"afade=t=in:d=0.3,afade=t=out:st={fade_out:.3f}:d=0.8",
           "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", BITRATE, "-map_metadata", "-1", str(target))


def make(entry: dict, catalog_dir: Path, songs_dir: Path) -> dict:
    song_id, song_file = entry["id"], entry["file"]
    if not SONG_ID.fullmatch(song_id) or not SONG_FILE.fullmatch(song_file):
        raise ValueError(f"invalid catalog entry {song_id!r}")
    cache = song_cache(song_id)
    instrumental = one(cache / "sep1", "*(Instrumental)*.wav")
    if "guide_start" in entry:
        start = float(entry["guide_start"])
        seconds = float(entry.get("guide_seconds", TARGET_SECONDS))
        source, fraction = "manual", None
    else:
        lead = one(cache / "sep3", "*(noreverb)*.wav")
        start, seconds, fraction = pick_window(lead_voicing(lead))
        source = "auto"
    out = catalog_dir / "guides"
    out.mkdir(exist_ok=True)
    cut(songs_dir / song_file, start, seconds, out / f"{song_id}-vocal.mp3")
    cut(instrumental, start, seconds, out / f"{song_id}-karaoke.mp3")
    info = {"start": start, "seconds": seconds, "source": source, "voiced": fraction}
    (out / f"{song_id}.json").write_text(json.dumps(info) + "\n")
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("songs", nargs="*", help="song ids (default: every enabled song)")
    ap.add_argument("--catalog", type=Path, default=ROOT / "catalog" / "songs.json")
    ap.add_argument("--songs-dir", type=Path, default=ROOT / "songs")
    args = ap.parse_args()
    entries = [e for e in json.loads(args.catalog.read_text())["songs"] if e.get("enabled", True) is not False]
    if args.songs:
        entries = [e for e in entries if e["id"] in set(args.songs)]
    failed = 0
    for entry in entries:
        try:
            info = make(entry, args.catalog.parent, args.songs_dir)
            m, s = divmod(info["start"], 60)
            voiced = f", {info['voiced']:.0%} sung" if info["voiced"] is not None else ""
            print(f"{entry['id']:28s} {int(m)}:{s:05.2f} for {info['seconds']:.1f} s ({info['source']}{voiced})")
        except (FileNotFoundError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
            failed += 1
            print(f"{entry['id']:28s} skipped: {error}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
