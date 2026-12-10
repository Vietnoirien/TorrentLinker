"""Folders a connected Sonarr or Radarr owns, and the refusal that names the owner (#241).

While an instance is connected and answers, its root folders and its download clients'
category folders are its own: Ranger, Auto, Replace and Fichiers leave them alone unless the
Owner overrides one action (ADR-0036 Ownership). Only what is proven is guarded:

- a root folder or a client directory that maps to exactly one existing folder of this app;
- a category folder that a Torrent Client shows holding a torrent of that category in a folder
  named like the category.

A path nothing proves is not guarded, and an instance that does not answer guards nothing.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from torrentlinker.arr_preview import rows, source_mapping
from torrentlinker.arr_sources import ArrConnections, ArrSource
from torrentlinker.paths import PathMapper


class ArrGuard:
    def __init__(
        self,
        setup,
        make_source: Callable[[str, str], ArrSource] = ArrSource,
        ttl: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.setup, self.connections = setup, ArrConnections(setup)
        self.make_source, self.ttl, self.clock = make_source, ttl, clock
        self._lock = threading.Lock()
        self._cache: tuple[str, float, list[tuple[str, Path]]] | None = None

    def folders(self) -> list[tuple[str, Path]]:
        """Every owned folder in this app's paths, with its owner's name."""
        state = self.connections.state()
        if not state:
            return []
        stamp = json.dumps(state, sort_keys=True)
        with self._lock:
            if self._cache and self._cache[0] == stamp and self.clock() - self._cache[1] < self.ttl:
                return self._cache[2]
        found: list[tuple[str, Path]] = []
        for app, details in sorted(state.items()):
            name = details.get("instance_name") or app.title()
            label = app.title() if name.lower() == app else f"{app.title()} ({name})"
            try:
                key = self.setup.secrets.get(ArrConnections._credential(app, details["url"]))
                if key:
                    found += [(label, p) for p in self._owned(details["url"], key)]
            except Exception:  # noqa: BLE001 - an instance that does not answer owns nothing
                continue
        with self._lock:
            self._cache = (stamp, self.clock(), found)
        return found

    def _owned(self, url: str, key: str) -> set[Path]:
        source = self.make_source(url, key)
        candidates = [*self.setup.roots, *(f.path for f in self.setup.settings.library_folders)]
        owned: set[Path] = set()
        for row in rows(source, "rootfolder"):
            if found := source_mapping(PurePosixPath(row.get("path") or ""), candidates):
                owned.add(found)
        categories: set[str] = set()
        for client in rows(source, "downloadclient"):
            for field in client.get("fields") or []:
                name, value = str(field.get("name", "")).lower(), field.get("value")
                if not isinstance(value, str) or not value:
                    continue
                if name.endswith("category"):
                    categories.add(value)
                elif name in {"tvdirectory", "moviedirectory"} and (
                    found := source_mapping(PurePosixPath(value), candidates)
                ):
                    owned.add(found)
        return owned | self._category_folders(categories)

    def _category_folders(self, categories: set[str]) -> set[Path]:
        folders: set[Path] = set()
        if not categories:
            return folders
        for profile in self.setup.settings.client_profiles:
            try:
                scope = self.setup.for_client(profile.id)
                mapper = PathMapper(scope.settings.path_mappings)
                torrents = scope.client().torrents(with_files=False)
            except Exception:  # noqa: BLE001 - this client does not answer: nothing proven
                continue
            for torrent in torrents:
                local = Path(mapper.to_local(str(torrent.save_path)))
                if torrent.category in categories and local.name == torrent.category:
                    folders.add(Path(os.path.realpath(local)))
        return folders

    def owner(self, path: Path) -> str | None:
        """The refusal naming who manages `path` (or a folder inside it), else None."""
        target = Path(os.path.realpath(path))
        for label, folder in self.folders():
            if target.is_relative_to(folder) or folder.is_relative_to(target):
                return f"{label} manages this folder."
        return None
