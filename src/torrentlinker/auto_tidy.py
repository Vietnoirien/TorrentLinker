"""Auto: a download that finishes in an Auto provenance is ranged like the rest (#212, #223).

A provenance with Auto on (the default for a Download Folder, off for an old library) ranges
each release that finishes while it is on: the same move and rename as Ranger, queued as a
Tâche, to the provenance's pinned library or, for Automatique, the one the kind and the
placement rule pick. The board worker also reconciles completed releases missed by this
completion watcher, including unfinished naming in destination libraries.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from guessit import guessit

from torrentlinker.archives import ArchiveError, Unpacked, unpack, unpacked
from torrentlinker.domain import LocalItem
from torrentlinker.media import VIDEO
from torrentlinker.storage_moves import refusal

ACTOR = "Rangement automatique"


class AutoTidy:
    def __init__(
        self,
        directory: Path,
        enqueue: Callable[[str, str, list[dict[str, Any]]], Any],
        release_media: Callable[[str, str], dict] = lambda client, key: {},
        owner_of: Callable[[Path], str | None] = lambda path: None,
        kept_library: Callable[[str, dict], str] | None = None,
        unpack_on_completion: Callable[[], bool] = lambda: False,
    ):
        """`enqueue(label, actor, rows)` queues a batch of {top, prov, kind, title}."""
        self.enqueue = enqueue
        self.release_media = release_media
        self.owner_of = owner_of  # who manages a folder (a connected Sonarr or Radarr)
        # `kept_library(infohash, media)`: the library a followed title keeps, or "" (#247).
        self.kept_library = kept_library
        self.unpack_on_completion = unpack_on_completion  # the switch (#261, ADR-0007)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(directory / "auto-tidy.sqlite", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS seen (client TEXT, hash TEXT, PRIMARY KEY(client, hash));
                CREATE TABLE IF NOT EXISTS tidied (
                    client TEXT, hash TEXT, at REAL, state TEXT, detail TEXT,
                    PRIMARY KEY(client, hash));
                """
            )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def results(self) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT * FROM tidied ORDER BY at DESC LIMIT 50").fetchall()
        return [dict(r) for r in rows]

    def poll(self, client_id: str, client, roots: list[Path]) -> list[str]:
        """Read completion from the mapped client even when no UI refresh is running."""
        return self.tick(client_id, client.torrents(with_files=False), roots, client.files)

    def tick(
        self,
        client_id: str,
        torrents,
        roots: list[Path],
        files: Callable[[str], dict[str, int]] | None = None,
    ) -> list[str]:
        """Remember what is still downloading in an Auto provenance; range what finished.
        `files(hash)` reads a finished torrent's files from its client: the snapshot the
        loop gets is read without them."""
        queued = []
        for torrent in torrents:
            where = Path(torrent.save_path)
            root = next((r for r in roots if where == r or where.is_relative_to(r)), None)
            if root is None:
                continue
            key = (client_id, torrent.hash.lower())
            with self._lock, self._db:
                if torrent.progress < 1:
                    self._db.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", key)
                    continue
                known = self._db.execute(
                    "SELECT 1 FROM seen WHERE client=? AND hash=?", key
                ).fetchone()
                tidied = self._db.execute(
                    "SELECT 1 FROM tidied WHERE client=? AND hash=?", key
                ).fetchone()
            if not known or tidied or "check" in torrent.state.lower():
                continue
            if refusal(torrent):
                continue  # under Reseed Verification or a Link Folder: never moved
            if self.owner_of(where):
                continue  # managed by another app: left alone, looked at again next minute
            if not torrent.files and files is not None:
                try:
                    torrent = replace(torrent, files=files(torrent.hash))
                except Exception:  # noqa: BLE001 - the client did not answer: next minute
                    continue
            if not torrent.files:
                continue  # its files are not known yet: tried again next minute
            queued.append(self._queue(client_id, torrent, root))
        return queued

    def range_one(
        self, client_id: str, torrent, files: Callable[[str], dict[str, int]] | None = None
    ) -> str:
        """Range one finished torrent where it lies, whatever its folder's role (an adopted
        download, #258). "" while it cannot be ranged yet; else what happened, once: the
        torrent is remembered like any other Auto completion."""
        key = (client_id, torrent.hash.lower())
        with self._lock:
            if self._db.execute("SELECT 1 FROM tidied WHERE client=? AND hash=?", key).fetchone():
                return "done"
        where = Path(torrent.save_path)
        if torrent.progress < 1 or "check" in torrent.state.lower() or refusal(torrent):
            return ""
        if self.owner_of(where):
            return ""
        if not torrent.files and files is not None:
            try:
                torrent = replace(torrent, files=files(torrent.hash))
            except Exception:  # noqa: BLE001 - the client did not answer: tried again
                return ""
        if not torrent.files:
            return ""
        return self._queue(client_id, torrent, where)

    def _kept(self, client_id: str, infohash: str) -> str:
        if self.kept_library is None:
            return ""
        try:
            return self.kept_library(infohash, self.release_media(client_id, infohash))
        except Exception:  # noqa: BLE001 - routing as usual rather than losing the release
            return ""

    def _queue(self, client_id: str, torrent, root: Path) -> str:
        save = Path(torrent.save_path)
        tops = sorted({Path(name).parts[0] for name in torrent.files})
        videos = sorted(n for n in torrent.files if Path(n).suffix.lower() in VIDEO)
        if not videos and self.unpack_on_completion():
            found = self._unpack(client_id, torrent, root)
            if found is not None:
                return found
        state, detail = "skipped", "No video in this torrent."
        kind = ""
        if videos:
            kind = "series" if guessit(videos[0]).get("type") == "episode" else "film"
        elif torrent.files and all(Path(name).suffix.lower() == ".iso" for name in torrent.files):
            media = self.release_media(client_id, torrent.hash.lower())
            if media.get("title") and media.get("year"):
                kind = {"tv": "series", "movie": "film"}.get(media.get("kind", ""), "")
        if kind:
            rows: list[dict[str, Any]] = [
                {"top": str(save / t), "prov": str(root), "kind": kind} for t in tops
            ]
            keep = self._kept(client_id, torrent.hash.lower())
            if keep:
                for row in rows:
                    row["keep"] = keep
            if len(tops) == 1:
                rows[0]["pack_members"] = [(client_id, torrent.hash.lower())]
            try:
                self.enqueue(f"Ranger {torrent.name}", ACTOR, rows)
                state, detail = "queued", str(root)
            except Exception as error:  # noqa: BLE001 - recorded, and never tried again
                state, detail = "failed", str(error)
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO tidied VALUES (?,?,?,?,?)",
                (client_id, torrent.hash.lower(), time.time(), state, detail),
            )
        return state

    # Unpack on completion (#261) ---------------------------------------------------------

    @staticmethod
    def _archive(torrent) -> Path | None:
        """The archive to open: the only .zip or .7z, or a rar's first volume."""
        found = []
        for name in sorted(torrent.files):
            low = Path(name).name.lower()
            if low.endswith((".zip", ".7z")):
                found.append(name)
            elif low.endswith(".rar") and not _later_volume(low):
                found.append(name)
        return Path(found[0]) if len(found) == 1 else None

    def _unpack(self, client_id: str, torrent, root: Path) -> str | None:
        """Unpack the release's archive into a new folder next to it and range that copy; the
        torrent keeps seeding the archive. None when the torrent holds no single archive."""
        name = self._archive(torrent)
        if name is None:
            return None
        save = Path(torrent.save_path)
        path = save / name
        try:
            target = unpacked(LocalItem(path, {name.name: path.stat().st_size}))
            if target is None:
                raise ArchiveError(
                    "The archive cannot be read: rar and 7z need 7-Zip (or unrar for rar)."
                )
            unpack(target)  # never overwrites; a failure removes only the folder it made
        except (OSError, ArchiveError) as error:
            detail = f"Not unpacked, the archive is untouched: {error}"
            return self._record(client_id, torrent, "failed", detail)
        return self._range_unpacked(client_id, torrent, root, target)

    def _range_unpacked(self, client_id: str, torrent, root: Path, target: Unpacked) -> str:
        folder = target.item.path
        videos = sorted(n for n in target.item.files if Path(n).suffix.lower() in VIDEO)
        if not videos:
            return self._record(client_id, torrent, "skipped", "No video in the unpacked archive.")
        kind = "series" if guessit(videos[0]).get("type") == "episode" else "film"
        row: dict[str, Any] = {"top": str(folder), "prov": str(root), "kind": kind}
        if keep := self._kept(client_id, torrent.hash.lower()):
            row["keep"] = keep
        try:
            self.enqueue(f"Ranger {folder.name}", ACTOR, [row])
        except Exception as error:  # noqa: BLE001 - recorded, and never tried again
            return self._record(client_id, torrent, "failed", str(error))
        return self._record(client_id, torrent, "queued", f"Unpacked to {folder}")

    def _record(self, client_id: str, torrent, state: str, detail: str) -> str:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO tidied VALUES (?,?,?,?,?)",
                (client_id, torrent.hash.lower(), time.time(), state, detail),
            )
        return state


def _later_volume(name: str) -> bool:
    """`x.part02.rar` and the like: a volume 7-Zip finds from the first one."""
    stem = name.removesuffix(".rar")
    _, _, number = stem.rpartition(".part")
    return number.isdigit() and int(number) > 1
