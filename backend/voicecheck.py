"""Is this recording singing? A cheap CPU check that runs before any GPU time is spent.

Seed-VC copies how the reference is delivered: a spoken or read reference gives a choppy,
talky cover even when the timbre is right (see Observation.MD). cover.py already warns about
this using librosa's pYIN; this module repeats the same measurement with a small YIN pitch
tracker written in numpy, so the API can reject the recording up front.

Singing holds notes: voiced runs last about a second and the pitch barely moves between
20 ms frames (~0.2 semitones). Speech is choppy (runs ~0.3-0.4 s) and glides constantly
(~0.4-0.5 semitones). Both conditions must look like speech before a take is rejected, so a
real singer is not turned away by one borderline number.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

HOP_SECONDS = 0.02
FMIN, FMAX = 65.0, 1100.0
YIN_THRESHOLD = 0.2
GATE_DB = 35.0  # frames this far below the loudest part count as silence
# pYIN (used by cover.py) carries a note across brief dropouts; plain YIN does not.
# Bridge gaps up to 60 ms and drop blips up to 40 ms so run lengths compare.
BRIDGE_FRAMES = 3
BLIP_FRAMES = 2

# Same limits as cover.py's speech warning.
SPEECH_MAX_RUN_SECONDS = 0.6
SPEECH_MIN_JITTER_ST = 0.3
# Less than this much clearly pitched sound, or only scattered blips of it: noise, a phone
# playing the song, whispering or mumbling. Real sung takes measured 0.4-1.7 s mean runs;
# a song played into the mic measured 0.17 s.
MIN_VOICED_SECONDS = 2.5
MIN_MEAN_RUN_SECONDS = 0.25


@dataclass
class SingingStats:
    voiced_seconds: float
    mean_run_seconds: float
    jitter_semitones: float
    median_f0: float | None

    @property
    def looks_like_speech(self) -> bool:
        return self.mean_run_seconds < SPEECH_MAX_RUN_SECONDS and self.jitter_semitones > SPEECH_MIN_JITTER_ST

    @property
    def too_little_voice(self) -> bool:
        return self.voiced_seconds < MIN_VOICED_SECONDS or self.mean_run_seconds < MIN_MEAN_RUN_SECONDS


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as reader:
        if reader.getsampwidth() != 2:
            raise wave.Error("expected 16-bit PCM")
        rate, channels = reader.getframerate(), reader.getnchannels()
        data = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def track_pitch(y: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
    """YIN f0 per 20 ms frame. Returns (f0 in Hz, voiced mask)."""
    hop = int(rate * HOP_SECONDS)
    tau_min, tau_max = int(rate / FMAX), int(rate / FMIN) + 1
    n = 1 << int(np.ceil(np.log2(tau_max)))  # integration window, >= the longest period
    width = n + tau_max
    if len(y) < width:
        return np.zeros(0), np.zeros(0, dtype=bool)
    count = 1 + (len(y) - width) // hop
    frames = np.lib.stride_tricks.sliding_window_view(y, width)[::hop][:count].astype(np.float64)

    # Difference function d(tau) = e(0) + e(tau) - 2 r(tau), with r from one FFT per frame.
    size = 1 << int(np.ceil(np.log2(width + n)))
    spec_full = np.fft.rfft(frames, size)
    spec_head = np.fft.rfft(frames[:, :n], size)
    r = np.fft.irfft(spec_full * np.conj(spec_head), size)[:, :tau_max + 1]
    squares = np.cumsum(np.pad(frames ** 2, ((0, 0), (1, 0))), axis=1)
    energy = squares[:, n:n + tau_max + 1] - squares[:, :tau_max + 1]
    d = np.maximum(energy[:, :1] + energy - 2 * r, 0.0)

    # Cumulative mean normalised difference.
    cmnd = np.ones_like(d)
    running = np.cumsum(d[:, 1:], axis=1)
    taus = np.arange(1, tau_max + 1)
    cmnd[:, 1:] = d[:, 1:] * taus / np.maximum(running, 1e-12)

    f0 = np.zeros(count)
    voiced = np.zeros(count, dtype=bool)
    loudness = 10 * np.log10(np.mean(frames[:, :n] ** 2, axis=1) + 1e-12)
    loud_enough = loudness > loudness.max() - GATE_DB
    window = cmnd[:, tau_min:tau_max]
    below = window < YIN_THRESHOLD
    for i in np.flatnonzero(loud_enough & below.any(axis=1)):
        tau = int(np.argmax(below[i])) + tau_min
        while tau + 1 < tau_max and cmnd[i, tau + 1] < cmnd[i, tau]:
            tau += 1  # walk down to the local minimum
        a, b, c = cmnd[i, tau - 1], cmnd[i, tau], cmnd[i, tau + 1] if tau + 1 <= tau_max else cmnd[i, tau]
        bend = a - 2 * b + c
        offset = 0.5 * (a - c) / bend if bend > 0 else 0.0
        f0[i] = rate / (tau + float(np.clip(offset, -1, 1)))
        voiced[i] = True
    return f0, voiced


def _runs(mask: np.ndarray) -> np.ndarray:
    """(start, end) index pairs of the True runs in mask."""
    edges = np.flatnonzero(np.diff(np.r_[0, mask.astype(int), 0]))
    return edges.reshape(-1, 2)


def smooth_voicing(voiced: np.ndarray) -> np.ndarray:
    voiced = voiced.copy()
    for start, end in _runs(~voiced):
        if start > 0 and end < len(voiced) and end - start <= BRIDGE_FRAMES:
            voiced[start:end] = True
    for start, end in _runs(voiced):
        if end - start <= BLIP_FRAMES:
            voiced[start:end] = False
    return voiced


def singing_stats(path: Path) -> SingingStats:
    y, rate = read_wav(path)
    f0, pitched = track_pitch(y, rate)
    voiced = smooth_voicing(pitched)
    # Bridged frames have no pitch of their own: jitter uses only measured frames inside runs.
    measured = voiced & pitched
    fps = 1 / HOP_SECONDS
    if not voiced.any():
        return SingingStats(0.0, 0.0, 0.0, None)
    runs = np.diff(_runs(voiced), axis=1).ravel() / fps
    semitones = 12 * np.log2(f0[measured])
    jitter = float(np.median(np.abs(np.diff(semitones)))) if semitones.size > 2 else 0.0
    return SingingStats(
        voiced_seconds=float(voiced.sum() / fps),
        mean_run_seconds=float(runs.mean()),
        jitter_semitones=jitter,
        median_f0=float(np.median(f0[measured])),
    )
