"""A read-only MusicBrainz client for the music follows (#267): an artist, a release group.

MusicBrainz is asked for a name and a year when a follow is made, never to find releases (the
Trackers' own listings carry the ids). One request a second, as its terms ask, and a User-Agent
that names TorrentLinker only. Tests replace the client with a fake: nothing here runs there.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from torrentlinker import net

BASE = "https://musicbrainz.org/ws/2"
USER_AGENT = "TorrentLinker (+https://github.com/Vietnoirien/TorrentLinker)"
_PACE = 1.1  # seconds between two requests
_pace = threading.Lock()
_last = 0.0


def _credit(group: dict[str, Any]) -> tuple[str, list[str]]:
    credits = group.get("artist-credit") or []
    name = "".join(c.get("name", "") + c.get("joinphrase", "") for c in credits)
    return name, [c["artist"]["id"] for c in credits if c.get("artist", {}).get("id")]


class MusicBrainz:
    def _get(self, path: str, **params: str) -> dict[str, Any]:
        global _last
        with _pace:
            wait = _last + _PACE - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                with net.client(timeout=15, headers={"User-Agent": USER_AGENT}) as http:
                    answer = http.get(f"{BASE}/{path}", params={**params, "fmt": "json"})
            finally:
                _last = time.monotonic()
        answer.raise_for_status()
        return dict(answer.json())

    def artist(self, mbid: str) -> dict[str, Any]:
        found = self._get(f"artist/{mbid}")
        return {"id": found["id"], "name": found.get("name", "")}

    def release_group(self, mbid: str) -> dict[str, Any]:
        found = self._get(f"release-group/{mbid}", inc="artist-credits")
        artist, ids = _credit(found)
        return {
            "id": found["id"], "title": found.get("title", ""), "artist": artist,
            "artist_ids": ids, "year": str(found.get("first-release-date") or "")[:4],
            "type": str(found.get("primary-type") or "").lower(),
        }  # fmt: skip
