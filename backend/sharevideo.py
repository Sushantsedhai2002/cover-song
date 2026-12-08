"""Render a short vertical (9:16) video of a finished cover for TikTok, Reels and Shorts.

The video is the chosen stretch of the cover with an animated background, a live waveform, the
song title, timed lyrics when the catalog has them, an "AI cover" label, and the site address so
people who see it know where to make their own. Rendering is CPU-only ffmpeg on the API server
(about 1 CPU-second per second of video at 720x1280), so the GPU is never involved.

All text goes through libass (an ASS subtitle file), which shapes Devanagari correctly.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .catalog import LyricLine

WIDTH, HEIGHT, FPS = 720, 1280, 30
LENGTHS = (15, 30, 45, 60)
RENDER_TIMEOUT = 150

# Brand colours from the web app (styles.css), as ffmpeg 0xRRGGBB and ASS &HBBGGRR&.
BG_DARK, BG_MID = "0x111817", "0x26392f"
ACCENT = "0xd7ef9a"
ASS_TEXT, ASS_MUTED, ASS_ACCENT = "&H00E8F0ED", "&H00A7B0A3", "&H009AEFD7"

LABELS = {
    "en": {"tag": "AI COVER · MY VOICE", "by": "Originally by {artist}", "cta": "Make yours at {site}"},
    "ne": {"tag": "AI कभर · मेरो आवाजमा", "by": "मूल गायक: {artist}", "cta": "आफ्नो आवाजमा बनाउनुहोस्: {site}"},
}

# ffmpeg parses only our own files here, but keep it boxed in like the upload decoder.
_RENDER_LIMITS = (
    "import os, resource, sys\n"
    "resource.setrlimit(resource.RLIMIT_CPU, (240, 240))\n"
    "resource.setrlimit(resource.RLIMIT_AS, (4096 << 20, 4096 << 20))\n"  # virtual size: x264 threads + shared libs

    "resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n"
)


class VideoError(RuntimeError):
    pass


@dataclass
class ShareRequest:
    start: float
    seconds: int
    lang: str


def audio_duration(path: Path) -> float:
    command = [sys.executable, "-I", "-c", _RENDER_LIMITS, "ffprobe", "-v", "error",
               "-protocol_whitelist", "file", "-show_entries", "format=duration", "-of", "json", str(path)]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                                start_new_session=True)
        return float(json.loads(result.stdout or b"{}")["format"]["duration"])
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
        raise VideoError("could not read the cover's duration") from error


def _ass_text(text: str) -> str:
    """Plain text for an ASS Dialogue line: no override blocks, no line-break escapes."""
    return " ".join(text.replace("\\", "/").replace("{", "(").replace("}", ")").split())


def _clock(seconds: float) -> str:
    centis = max(0, int(round(seconds * 100)))
    hours, rest = divmod(centis, 360000)
    minutes, rest = divmod(rest, 6000)
    return f"{hours}:{minutes:02d}:{rest // 100:02d}.{rest % 100:02d}"


def build_ass(*, title: str, artist: str, site: str, lang: str, seconds: float,
              lines: list[LyricLine]) -> str:
    labels = LABELS.get(lang, LABELS["en"])
    font = "Noto Sans"
    # Long titles get smaller type so they stay within two lines above the artist line.
    title_size = 74 if len(title) <= 16 else 58 if len(title) <= 30 else 46
    # Layout keeps clear of the app UI that TikTok/Reels/Shorts draw over the top ~7% and
    # bottom ~20% of the frame.
    styles = [
        # Name, size, colour, bold, alignment (8 = top centre, 2 = bottom centre), margin V
        ("Tag", 26, ASS_ACCENT, 1, 8, 130),
        ("Title", title_size, ASS_TEXT, 1, 8, 185),
        ("Artist", 30, ASS_MUTED, 0, 8, 390),
        ("Lyric", 44, ASS_TEXT, 1, 8, 810),
        ("Cta", 30, ASS_ACCENT, 1, 2, 285),
    ]
    out = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
    ]
    for name, size, colour, bold, align, margin in styles:
        out.append(f"Style: {name},{font},{size},{colour},{colour},&H80000000,&H00000000,{-bold},0,0,0,"
                   f"100,100,0,0,1,0,2,{align},60,60,{margin},1")
    out += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    whole = (_clock(0), _clock(seconds))

    def event(style, start, end, text):
        out.append(f"Dialogue: 0,{start},{end},{style},,0,0,0,,{_ass_text(text)}")

    event("Tag", *whole, labels["tag"])
    event("Title", *whole, title)
    if artist:
        event("Artist", *whole, labels["by"].format(artist=artist))
    for index, line in enumerate(lines):
        end = lines[index + 1].t if index + 1 < len(lines) else seconds
        if end - line.t >= 0.2:
            fade = r"{\fad(150,150)}"
            out.append(f"Dialogue: 0,{_clock(line.t)},{_clock(min(end, seconds))},Lyric,,0,0,0,,"
                       f"{fade}{_ass_text(line.text)}")
    event("Cta", *whole, labels["cta"].format(site=site))
    return "\n".join(out) + "\n"


def render(cover: Path, target: Path, *, request: ShareRequest, title: str, artist: str, site: str,
           lines: list[LyricLine], work_dir: Path) -> None:
    seconds = request.seconds
    cover, target, work_dir = cover.resolve(), target.resolve(), work_dir.resolve()
    ass = work_dir / "share.ass"
    ass.write_text(build_ass(title=title, artist=artist, site=site, lang=request.lang, seconds=seconds,
                             lines=lines), encoding="utf-8")
    fade_out = max(0.0, seconds - 1.2)
    graph = ";".join([
        f"gradients=s={WIDTH}x{HEIGHT}:r={FPS}:c0={BG_DARK}:c1={BG_MID}:c2={BG_DARK}:n=3:speed=0.008"
        f":x0=0:y0=0:x1={WIDTH}:y1={HEIGHT}:d={seconds}[bg]",
        f"[0:a]afade=t=in:d=0.4,afade=t=out:st={fade_out:.2f}:d=1.2,asplit=2[sound][scope]",
        f"[scope]showwaves=s=600x220:mode=cline:rate={FPS}:scale=sqrt:draw=full:colors={ACCENT}[wave]",
        # Progress bar: an accent strip sliding into a dim 600x4 track under the waveform.
        f"color=c=0x35413b:s=600x4:r={FPS}:d={seconds}[track]",
        f"color=c={ACCENT}:s=600x4:r={FPS}:d={seconds}[fill]",
        f"[track][fill]overlay=x='-w+w*t/{seconds}':y=0:eval=frame[bar]",
        "[bg][wave]overlay=x=60:y=490:shortest=1[v1]",
        "[v1][bar]overlay=x=60:y=740[v2]",
        # The ASS path is ours (job folder, fixed name); quote it for the filter parser anyway.
        "[v2]ass=filename='" + str(ass).replace("\\", "/").replace("'", r"\'").replace(":", r"\:") + "'[video]",
    ])
    command = [
        sys.executable, "-I", "-c", _RENDER_LIMITS,
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-threads", "2",
        "-protocol_whitelist", "file", "-ss", f"{request.start:.2f}", "-t", str(seconds), "-i", str(cover),
        "-filter_complex", graph, "-map", "[video]", "-map", "[sound]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-t", str(seconds),
        "-movflags", "+faststart", "-map_metadata", "-1", str(target),
    ]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=RENDER_TIMEOUT,
                                start_new_session=True, cwd=work_dir)
    except subprocess.TimeoutExpired as error:
        target.unlink(missing_ok=True)
        raise VideoError("render timed out") from error
    finally:
        ass.unlink(missing_ok=True)
    if result.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise VideoError(f"ffmpeg failed: {result.stderr.decode(errors='replace')[-400:]}")
