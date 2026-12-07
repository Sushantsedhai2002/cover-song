"""The fixed song catalog. Users pick an id; file names never come from the client."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

SONG_ID = re.compile(r"^[a-z0-9_]{1,64}$")
SONG_FILE = re.compile(r"^[A-Za-z0-9_.-]{1,128}\.(wav|mp3|flac)$")


@dataclass(frozen=True)
class Song:
    id: str
    title: str
    artist: str
    file: str

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "artist": self.artist}


def load_catalog(path: Path) -> dict[str, Song]:
    data = json.loads(path.read_text())
    songs: dict[str, Song] = {}
    for entry in data["songs"]:
        if entry.get("enabled", True) is False:
            continue
        song = Song(id=entry["id"], title=entry["title"], artist=entry.get("artist", ""), file=entry["file"])
        if not SONG_ID.fullmatch(song.id) or not SONG_FILE.fullmatch(song.file) or ".." in song.file:
            raise ValueError(f"Invalid catalog entry: {entry!r}")
        if song.id in songs:
            raise ValueError(f"Duplicate song id: {song.id}")
        songs[song.id] = song
    return songs
