"""Decode untrusted uploads into a clean mono WAV reference, without spending GPU time."""

from __future__ import annotations

import array
import math
import subprocess
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

from . import voicecheck

SAMPLE_RATE = 44100
# Demuxers browsers and phones produce: WebM/Opus, MP4/AAC (Safari), Ogg, WAV, MP3, FLAC.
FORMATS = "wav,mp3,flac,mov,mp4,m4a,matroska,webm,ogg,aac"
DECODE_TIMEOUT = 30
SILENCE_DBFS = -50.0

# ffmpeg parses attacker-controlled bytes, so it runs with hard CPU, memory and file-size
# limits applied in the child just before exec (preexec_fn is unsafe in threaded servers).
_LIMITED_EXEC = (
    "import os, resource, sys\n"
    "resource.setrlimit(resource.RLIMIT_CPU, (20, 20))\n"
    "resource.setrlimit(resource.RLIMIT_AS, (1536 << 20, 1536 << 20))\n"
    "resource.setrlimit(resource.RLIMIT_FSIZE, (32 << 20, 32 << 20))\n"
    "resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n"
)


class AudioError(ValueError):
    """A user-facing reason the recording cannot be used. The code lets the browser translate it."""

    def __init__(self, message: str, code: str, **params):
        super().__init__(message)
        self.code = code
        self.params = params


@dataclass
class Reference:
    seconds: float
    rms_dbfs: float


def decode_reference(source: Path, target: Path, *, min_seconds: float, max_seconds: float) -> Reference:
    command = [
        sys.executable, "-I", "-c", _LIMITED_EXEC,
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-threads", "1", "-max_alloc", str(256 << 20),
        "-protocol_whitelist", "file", "-format_whitelist", FORMATS,
        "-i", str(source),
        "-t", str(max_seconds), "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", "-f", "wav", str(target),
    ]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, timeout=DECODE_TIMEOUT, start_new_session=True)
    except subprocess.TimeoutExpired as error:
        target.unlink(missing_ok=True)
        raise AudioError("This recording took too long to read. Try a shorter clip.", "decode_timeout") from error
    if result.returncode != 0 or not target.is_file():
        target.unlink(missing_ok=True)
        raise AudioError("We couldn't read this audio. Record in the browser or choose a WAV, MP3, M4A or WebM file.",
                         "unreadable")
    try:
        info = analyse(target)
    except (wave.Error, EOFError) as error:
        target.unlink(missing_ok=True)
        raise AudioError("We couldn't read this audio. Try recording again.", "unreadable") from error
    if info.seconds < min_seconds:
        target.unlink(missing_ok=True)
        raise AudioError(f"Your recording is {info.seconds:.1f} seconds long. Sing for at least {min_seconds} seconds.",
                         "too_short", seconds=round(info.seconds, 1), min=min_seconds)
    if info.rms_dbfs < SILENCE_DBFS:
        target.unlink(missing_ok=True)
        raise AudioError("We couldn't hear any singing. Check your microphone and sing a little louder.", "silent")
    check_singing(target)
    return info


def check_singing(path: Path) -> None:
    """Reject takes that would waste GPU time on a poor cover: speech, or almost no clear voice."""
    try:
        stats = voicecheck.singing_stats(path)
    except (wave.Error, ValueError, MemoryError):
        return  # the decoder already accepted it; let the pipeline decide
    if stats.too_little_voice:
        path.unlink(missing_ok=True)
        raise AudioError("We couldn't hear a clear singing voice. Sing the melody out loud, close to the "
                         "microphone, without music playing from a speaker.", "no_singing")
    if stats.looks_like_speech:
        path.unlink(missing_ok=True)
        raise AudioError("That sounded like talking. Sing it: hold the notes the way you would in the song.",
                         "sounds_like_speech")


def analyse(path: Path) -> Reference:
    with wave.open(str(path), "rb") as reader:
        if reader.getsampwidth() != 2 or reader.getnchannels() != 1:
            raise wave.Error("unexpected format")
        frames = reader.getnframes()
        rate = reader.getframerate()
        samples = array.array("h")
        samples.frombytes(reader.readframes(frames))
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return Reference(0.0, -120.0)
    # Loudness of the louder half of 50 ms windows: pauses between phrases don't count as silence.
    window = rate // 20
    energies = []
    for start in range(0, len(samples) - window + 1, window):
        chunk = samples[start:start + window]
        energies.append(sum(s * s for s in chunk) / window)
    if not energies:
        energies = [sum(s * s for s in samples) / len(samples)]
    energies.sort()
    loud = energies[len(energies) // 2:]
    mean = sum(loud) / len(loud)
    rms_dbfs = 20 * math.log10(math.sqrt(mean) / 32768) if mean > 0 else -120.0
    return Reference(seconds=frames / rate, rms_dbfs=rms_dbfs)


def probe_mp3(path: Path) -> bool:
    """True if the worker's upload is an MP3 with audio, so nothing else is ever served as a cover."""
    import json

    command = [
        sys.executable, "-I", "-c", _LIMITED_EXEC,
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", "mp3",
        "-show_entries", "format=format_name,duration:stream=codec_type,codec_name",
        "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=DECODE_TIMEOUT,
                                start_new_session=True)
        info = json.loads(result.stdout or b"{}")
    except (subprocess.TimeoutExpired, ValueError):
        return False
    if result.returncode != 0 or info.get("format", {}).get("format_name") != "mp3":
        return False
    streams = info.get("streams", [])
    if not streams or any(s.get("codec_type") != "audio" for s in streams):
        return False
    try:
        return float(info["format"].get("duration", 0)) >= 1.0
    except (TypeError, ValueError):
        return False
