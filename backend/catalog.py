"""The fixed song catalog. Users pick an id; file names never come from the client.

Each song can also have:
- a guide: a short clip the user listens to and then sings along with, so the reference is
  the song's own melody in the user's range. Made by tools/make_guides.py as
  catalog/guides/<id>.json plus <id>-vocal.mp3 (original mix) and <id>-karaoke.mp3 (music only).
- timed lyrics: catalog/lyrics/<id>.lrc ("[mm:ss.xx] line"), shown during the sing-along and
  burned into share videos. Add lyrics only for songs you have the rights to display.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

SONG_ID = re.compile(r"^[a-z0-9_]{1,64}$")
SONG_FILE = re.compile(r"^[A-Za-z0-9_.-]{1,128}\.(wav|mp3|flac)$")
LRC_LINE = re.compile(r"^\[(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\](.*)$")
GUIDE_KINDS = ("vocal", "karaoke")
MAX_LYRIC_CHARS = 120


@dataclass(frozen=True)
class LyricLine:
    t: float
    text: str


@dataclass(frozen=True)
class Guide:
    start: float
    seconds: float


@dataclass(frozen=True)
class Song:
    id: str
    title: str
    artist: str
    file: str
    guide: Guide | None = None
    lyrics: tuple[LyricLine, ...] = field(default_factory=tuple)

    def lines_between(self, start: float, end: float) -> list[LyricLine]:
        """Lyric lines shown in [start, end), timed relative to start. A line already on
        screen at start is kept and shown from 0."""
        result = []
        for index, line in enumerate(self.lyrics):
            following = self.lyrics[index + 1].t if index + 1 < len(self.lyrics) else float("inf")
            if line.t < end and following > start and line.text:
                result.append(LyricLine(round(max(0.0, line.t - start), 2), line.text))
        return result

    def public(self) -> dict:
        data = {"id": self.id, "title": self.title, "artist": self.artist, "guide": None}
        if self.guide:
            end = self.guide.start + self.guide.seconds
            data["guide"] = {
                "start": self.guide.start,
                "seconds": self.guide.seconds,
                "lines": [{"t": line.t, "text": line.text} for line in self.lines_between(self.guide.start, end)],
            }
        return data


def parse_lrc(text: str) -> tuple[LyricLine, ...]:
    lines = []
    for raw in text.splitlines():
        match = LRC_LINE.match(raw.strip())
        if not match:
            continue  # metadata tags such as [ar:...] and blank lines
        seconds = int(match.group(1)) * 60 + float(match.group(2))
        words = " ".join(match.group(3).split())[:MAX_LYRIC_CHARS]
        lines.append(LyricLine(round(seconds, 2), words))
    return tuple(sorted(lines, key=lambda line: line.t))


def guide_path(catalog_dir: Path, song_id: str, kind: str) -> Path:
    if kind not in GUIDE_KINDS or not SONG_ID.fullmatch(song_id):
        raise ValueError("bad guide request")
    return catalog_dir / "guides" / f"{song_id}-{kind}.mp3"


def _load_guide(catalog_dir: Path, song_id: str) -> Guide | None:
    """The clips and their position come from one make_guides.py run, so they always match.
    To move a guide, set guide_start in songs.json and run make_guides.py again."""
    info_path = catalog_dir / "guides" / f"{song_id}.json"
    if not info_path.is_file() or not all(guide_path(catalog_dir, song_id, k).is_file() for k in GUIDE_KINDS):
        return None
    info = json.loads(info_path.read_text())
    return Guide(start=round(float(info["start"]), 2), seconds=round(float(info["seconds"]), 2))


def load_catalog(path: Path) -> dict[str, Song]:
    data = json.loads(path.read_text())
    catalog_dir = path.parent
    songs: dict[str, Song] = {}
    for entry in data["songs"]:
        if entry.get("enabled", True) is False:
            continue
        song_id, song_file = entry["id"], entry["file"]
        if not SONG_ID.fullmatch(song_id) or not SONG_FILE.fullmatch(song_file) or ".." in song_file:
            raise ValueError(f"Invalid catalog entry: {entry!r}")
        if song_id in songs:
            raise ValueError(f"Duplicate song id: {song_id}")
        lrc = catalog_dir / "lyrics" / f"{song_id}.lrc"
        songs[song_id] = Song(
            id=song_id, title=entry["title"], artist=entry.get("artist", ""), file=song_file,
            guide=_load_guide(catalog_dir, song_id),
            lyrics=parse_lrc(lrc.read_text(encoding="utf-8")) if lrc.is_file() else (),
        )
    return songs
