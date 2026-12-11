"""Organisation of music (#266): `Artist/Album (Year)/01 - Title.flac` from a file's tags.

The tags say the artist, the album, its year, the disc, the track number and the title. A
multi-disc album (a disc tag "2/2", or tracks on several discs) gets a disc level, "Disc 1",
unless the template names the disc itself. Albums stay editions as in Médias: an album is the
files of one folder with one artist and one album tag, so the same album in two folders is two
editions, and two editions never share a destination folder.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from torrentlinker.audio_tags import AudioTags
from torrentlinker.organisation import clean, fill


def _flat(value: str) -> str:
    return value.replace("/", "-")  # a slash in a tag is not a folder level


def music_facts(tags: AudioTags, extension: str = "") -> dict[str, str]:
    """What the tokens say about one track: the tags, the track and the disc as numbers."""
    return {
        "artiste": _flat(tags.artist),
        "album": _flat(tags.album),
        "titre": _flat(tags.title),
        "année": tags.year,
        "disque": str(tags.disc),
        "piste": f"{tags.track:02d}" if tags.track else "",
        "extension": extension,
    }


def album_id(folder: Path, tags: AudioTags) -> str:
    """The edition's identity, as Médias gives it: the folder, the artist and the album."""
    key = f"{folder}|{tags.artist}|{tags.album}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def plan_music(files: Iterable[tuple[Path, AudioTags]], template: str) -> list[dict[str, Any]]:
    """The editions found in these tagged files, each with where its tracks go: the template's
    segments, the filename last. Disc level and distinct editions as the module says."""
    editions: dict[tuple[str, str, str], list[tuple[Path, AudioTags]]] = {}
    for path, tags in files:
        editions.setdefault((str(path.parent), tags.artist, tags.album), []).append((path, tags))
    plan: list[dict[str, Any]] = []
    taken: dict[tuple[str, ...], int] = {}
    named = "{disque}" in template or "{medium" in template.lower()
    for (folder, _artist, _album), tracks in sorted(editions.items()):
        tracks.sort(key=lambda pair: (pair[1].disc, pair[1].track, pair[0].name))
        multi = max(t.discs for _, t in tracks) > 1 or len({t.disc for _, t in tracks}) > 1
        moves: list[dict[str, Any]] = []
        for path, tags in tracks:
            segments = fill(template, music_facts(tags, path.suffix.lower()))
            segments[-1] = clean(segments[-1] + path.suffix.lower())
            if multi and not named:
                segments.insert(-1, f"Disc {tags.disc}")
            moves.append({"source": path, "segments": segments})
        key = tuple(moves[0]["segments"][:-1]) if moves else ()
        taken[key] = taken.get(key, 0) + 1
        if taken[key] > 1:  # another edition already lives in this folder
            for move in moves:
                level = len(move["segments"]) - 2 - (1 if multi and not named else 0)
                move["segments"][level] += f" (édition {taken[key]})"
        plan.append({
            "album_id": album_id(Path(folder), tracks[0][1]),
            "artist": tracks[0][1].artist, "album": tracks[0][1].album,
            "discs": 2 if multi else 1, "moves": moves,
        })  # fmt: skip
    return plan
