"""Import a connected Radarr in one click (#256, ADR-0036).

The import reads the dry run (`arr_preview`) and writes TorrentLinker records only, keyed by
(Source, Radarr movie id) so a re-run updates them in place. It never writes to Radarr, except
after the Owner confirms it in the request: one write per download client, `enable` false.

A run keeps a snapshot of everything read and a journal (`arr-import/<run id>/`), so an
interrupted run resumes where it stopped and a rollback (#258) can find what a run wrote:
every record carries the run that created it and the run that last changed it.

Until takeover, #241's guard keeps Radarr's folders owned. Takeover is either Radarr no longer
answering (probed from a background loop, several times in a row) or the confirmed write.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from torrentlinker.arr_preview import BUCKETS, rows
from torrentlinker.arr_sources import App, ArrConnections, ArrSource
from torrentlinker.organisation import template_error
from torrentlinker.web.security import atomic_private

logger = logging.getLogger(__name__)

NO_LIMIT_GB = 1_000_000  # the daily limits are lifted for a migrating user; the reserve stays
NO_LIMIT_TORRENTS = 1000
PROBE_EVERY = 300.0  # seconds between two probes of a Source waiting to be taken over
STOPPED_AFTER = 3  # consecutive probes that find the Source gone
FLUSH_EVERY = 25
UNFINISHED = ("running", "interrupted")


class ArrImport:
    def __init__(
        self,
        setup,
        follows,
        storage,
        *,
        clock: Callable[[], float] = time.time,
        make_source: Callable[[App], ArrSource] | None = None,
    ) -> None:
        self.setup, self.follows, self.storage, self.clock = setup, follows, storage, clock
        self.connections = ArrConnections(setup)
        self.make_source = make_source or self.connections.source
        self.dir = self.connections.path.parent / "arr-import"
        self.taken_path = self.connections.path.parent / "arr-takeover.json"
        self.db, self.lock = follows.db, follows.lock
        self._running = threading.Lock()
        self._probed: dict[str, float] = {}
        with self.lock, self.db:
            self.db.executescript(
                """
                CREATE TABLE IF NOT EXISTS arr_record (
                    source TEXT, kind TEXT, source_id TEXT, tmdb TEXT DEFAULT '',
                    title TEXT DEFAULT '', library TEXT DEFAULT '', follow TEXT DEFAULT '',
                    evidence TEXT DEFAULT '{}', digest TEXT, created_run TEXT, run TEXT,
                    updated REAL, PRIMARY KEY(source, kind, source_id));
                -- "Never propose" marks, from the Source's exclusions: no existing mechanism
                -- keeps a title the Owner never wants proposed.
                CREATE TABLE IF NOT EXISTS arr_never_propose (
                    source TEXT, tmdb TEXT, title TEXT DEFAULT '', year TEXT DEFAULT '',
                    created_run TEXT, run TEXT, PRIMARY KEY(source, tmdb));
                """
            )

    # -- Runs --------------------------------------------------------------------------------

    def _journals(self, app: str) -> list[dict[str, Any]]:
        found = []
        for path in self.dir.glob("*/journal.json"):
            try:
                journal = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if journal.get("source") == app:
                found.append(journal)
        return sorted(found, key=lambda j: (j["started"], j["seq"]))

    def _save(self, journal: dict[str, Any]) -> None:
        folder = self.dir / journal["run_id"]
        folder.mkdir(parents=True, exist_ok=True)
        atomic_private(folder / "journal.json", json.dumps(journal, sort_keys=True).encode())

    def _taken(self, app: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.taken_path.read_text()).get(app)
        except (OSError, ValueError):
            return None

    def status(self, app: App, run_id: str = "") -> dict[str, Any]:
        found = self._journals(app)
        if run_id:
            found = [j for j in found if j["run_id"] == run_id]
            if not found:
                raise ValueError("This import run does not exist.")
        return self._public(found[-1]) if found else {}

    def _public(self, journal: dict[str, Any]) -> dict[str, Any]:
        outcomes = journal["outcomes"]
        counts = {b: 0 for b in BUCKETS}
        reasons: dict[str, Counter] = {b: Counter() for b in BUCKETS}
        for bucket, reason in outcomes.values():
            counts[bucket] += 1
            reasons[bucket][reason] += 1
        return {
            "run_id": journal["run_id"],
            "source": journal["source"],
            "status": journal["status"],
            "started": journal["started"],
            "finished": journal.get("finished"),
            "error": journal.get("error", ""),
            "counts": counts,
            "reasons": {b: dict(sorted(r.items())) for b, r in reasons.items()},
            "records": journal["records"],
            "takeover": journal.get("takeover"),
            "waiting_for": "stop" if journal["status"] == "waiting" else "",
            "stop_hint": journal.get("stop_hint", ""),
            "probe_failures": journal.get("probe_failures", 0),
            "last_probe": journal.get("last_probe"),
            "deletable": journal.get("deletable", []) if journal.get("takeover") else [],
        }

    def run(self, app: App, *, confirm_disable_clients: bool = False) -> dict[str, Any]:
        """One click. Resumes an unfinished run of this Source, else starts a new one."""
        if app != "radarr":
            raise ValueError("Importing from Sonarr is not available yet.")
        if not self._running.acquire(blocking=False):
            raise ValueError("An import is already running.")
        try:
            source = self.make_source(app)
            unfinished = [j for j in self._journals(app) if j["status"] in UNFINISHED]
            journal = unfinished[-1] if unfinished else self._start(app, source)
            journal["status"], journal["error"] = "running", ""
            self._save(journal)
            try:
                self._execute(app, source, journal, confirm_disable_clients)
            except Exception as error:
                journal["status"] = "interrupted"
                journal["error"] = self.setup.secrets.redact(str(error))[:300]
                self._save(journal)
                raise
            return self._public(journal)
        finally:
            self._running.release()

    def _start(self, app: str, source: ArrSource) -> dict[str, Any]:
        journal = {
            "run_id": uuid.uuid4().hex[:12],
            "source": app,
            "started": self.clock(),
            "seq": len(list(self.dir.glob("*/journal.json"))),
            "status": "running",
            "steps": {},
            "outcomes": {},
            "records": {"created": 0, "updated": 0, "unchanged": 0},
            "done": [],
            "disabled": [],
            "probe_failures": 0,
        }
        self._save(journal)
        return journal

    def _execute(self, app, source, journal, confirm: bool) -> None:
        snapshot = self._read(app, source, journal)
        steps = journal["steps"]
        if "switches" not in steps:
            self._switches(snapshot, journal)
            steps["switches"] = "done"
            self._save(journal)
        self._profiles(snapshot, journal)
        self._films(app, snapshot, journal)
        self._exclusions(app, snapshot, journal)
        journal["deletable"] = self._deletable(app, snapshot)
        journal["stop_hint"] = self._stop_hint(app, snapshot)
        if (taken := self._taken(app)) and taken.get("url") == snapshot["status"]["url"]:
            journal["takeover"] = {"at": taken["at"], "how": taken["how"], "run_id": taken["run"]}
            journal["status"] = "taken_over"
        elif confirm:
            self._disable_clients(source, journal)
            self._take_over(app, snapshot["status"]["url"], journal, "confirmed")
        else:
            journal["status"] = "waiting"
        journal["finished"] = self.clock()
        self._save(journal)

    # -- Reading -----------------------------------------------------------------------------

    def _read(self, app: str, source: ArrSource, journal: dict[str, Any]) -> dict[str, Any]:
        path = self.dir / journal["run_id"] / "snapshot.json"
        if journal["steps"].get("read") == "done" and path.exists():
            return json.loads(path.read_text())
        from torrentlinker.arr_preview import preview

        def one(resource: str):
            result = source.request("GET", resource)
            return result if isinstance(result, dict) else {}

        system = one("system/status")
        clients = [
            {k: row.get(k) for k in ("id", "name", "implementation", "protocol", "enable")}
            for row in rows(source, "downloadclient")
        ]
        snapshot = {
            "run_id": journal["run_id"],
            "read_at": self.clock(),
            "system": {
                k: system.get(k)
                for k in ("appName", "instanceName", "version", "isDocker", "appData", "osName")
            },
            "preview": preview(self.setup, source, app),
            "naming": one("config/naming"),
            "mediamanagement": one("config/mediamanagement"),
            "profiles": [
                {k: p.get(k) for k in ("id", "name", "upgradeAllowed", "cutoff")}
                for p in rows(source, "qualityprofile")
            ],
            "exclusions": rows(source, "exclusions"),
            "download_clients": clients,
        }
        snapshot["status"] = snapshot["preview"]["source"]
        folder = self.dir / journal["run_id"]
        folder.mkdir(parents=True, exist_ok=True)
        atomic_private(path, json.dumps(snapshot, sort_keys=True).encode())
        journal["steps"]["read"] = "done"
        self._save(journal)
        return snapshot

    # -- Switches ----------------------------------------------------------------------------

    def _switches(self, snapshot: dict[str, Any], journal: dict[str, Any]) -> None:
        out = journal["outcomes"]
        movies = [
            r for b in BUCKETS for r in snapshot["preview"]["records"][b] if r["kind"] == "movie"
        ]
        profiles = {p["id"]: p for p in snapshot["profiles"]}
        used = {m.get("quality_profile_id") for m in movies}
        changes: dict[str, Any] = {
            "auto": True,
            "retry": True,
            "keep_library": True,
            "daily_gb": NO_LIMIT_GB,
            "daily_torrents": NO_LIMIT_TORRENTS,
        }
        if any(profiles.get(i, {}).get("upgradeAllowed") for i in used):
            changes["upgrade"] = True
        self.follows.set_settings(changes)
        out["setting:follows"] = ["imported", "switches_ticked"]
        with self.setup.lock:
            score = {**self.setup.settings.release_score, "trust_names": True}
            self.setup.settings.release_score = score
            self.setup.save()
        out["setting:trust_names"] = ["imported", "switch_ticked"]
        if snapshot["mediamanagement"].get("copyUsingHardlinks") is True:
            self.storage.set_link_into_library(True)  # applies on one disk only (ADR-0035)
            out["setting:link_into_library"] = ["imported", "hardlinks_on"]
        else:
            out["setting:link_into_library"] = ["skipped", "hardlinks_off"]
        out["setting:naming"] = self._naming(snapshot, movies)

    def _profiles(self, snapshot: dict[str, Any], journal: dict[str, Any]) -> None:
        """Each quality profile's ReleaseScore profile, written (or updated) by name (#257)."""
        from torrentlinker.release_score.preferences import Preferences, Profile

        found = snapshot["preview"].get("profiles", [])
        if not found:
            return
        with self.setup.lock:
            score = dict(self.setup.settings.release_score)
            profiles = {
                n: p.model_dump() for n, p in Preferences.model_validate(score).profiles.items()
            }
            for entry in found:
                made = entry["release_score"]
                profiles[made["name"]] = Profile.model_validate(made["profile"]).model_dump()
            self.setup.settings.release_score = {**score, "profiles": profiles}
            self.setup.save()
        self._save(journal)

    def _naming(self, snapshot: dict[str, Any], movies: list[dict[str, Any]]) -> list[str]:
        naming = snapshot["naming"]
        if naming.get("renameMovies") is not True:
            return ["skipped", "no_rename"]
        folder, name = naming.get("movieFolderFormat"), naming.get("standardMovieFormat")
        if not folder or not name:
            return ["skipped", "no_naming"]
        template = f"{folder}/{name}"
        if why := template_error(template):
            logger.info("Radarr's naming is not imported: %s", why)
            return ["unsupported", "naming_token"]
        libraries = {lib["path"] for lib in self.follows.libraries() if lib.get("kind") == "films"}
        used = {
            str(path)
            for m in movies
            if (path := self._library(snapshot, m, libraries)) not in ("", "auto")
        }
        for library in sorted(used):
            self.storage.set_template(library, "film", template)
        return ["imported", "naming_template"] if used else ["skipped", "no_library"]

    # -- Films -------------------------------------------------------------------------------

    @staticmethod
    def _library(snapshot: dict[str, Any], movie: dict[str, Any], libraries: set[str]) -> str:
        """The organised library of a film: the one that is, holds or lies inside its root."""
        root = next(
            (r for r in snapshot["preview"]["roots"] if r["source"] == movie.get("source_root")),
            None,
        )
        if not root or not root["local"]:
            return "auto"
        local = Path(root["local"])
        found = {
            lib
            for lib in libraries
            if Path(lib) == local or local.is_relative_to(lib) or Path(lib).is_relative_to(local)
        }
        return next(iter(found)) if len(found) == 1 else "auto"

    def _films(self, app: str, snapshot: dict[str, Any], journal: dict[str, Any]) -> None:
        preview = snapshot["preview"]
        files: dict[Any, list[dict[str, Any]]] = {}
        for record in preview["records"]["imported"]:
            if record["kind"] == "moviefile":
                files.setdefault(record["parent_id"], []).append(record)
        libraries = {lib["path"] for lib in self.follows.libraries()}
        out, done = journal["outcomes"], set(journal["done"])
        movies = sorted(
            ((b, r) for b in BUCKETS for r in preview["records"][b] if r["kind"] == "movie"),
            key=lambda pair: pair[1]["id"],
        )
        for number, (bucket, movie) in enumerate(movies, 1):
            key = f"movie:{movie['id']}"
            if key in done:
                continue
            tmdb = str(movie.get("tmdb_id") or "")
            held = bucket == "imported" and movie["reason"] == "verified_path"
            wanted = bucket == "skipped" and movie["reason"] == "no_file" and movie.get("monitored")
            if bucket == "skipped" and movie["reason"] == "no_file" and not wanted:
                out[key] = ["skipped", "no_file_unmonitored"]
            elif not (held or wanted) or not tmdb:
                out[key] = [bucket, movie["reason"]]
            else:
                self._record(
                    app, snapshot, movie, files.get(movie["id"], []), held, libraries, journal
                )
                out[key] = ["imported", "verified_path" if held else "wanted_film"]
            journal["done"].append(key)
            if number % FLUSH_EVERY == 0:
                self._save(journal)
        self._save(journal)

    def _record(self, app, snapshot, movie, files, held, libraries, journal) -> None:
        tmdb = str(movie["tmdb_id"])
        library = self._library(snapshot, movie, libraries)
        root = next(
            (r for r in snapshot["preview"]["roots"] if r["source"] == movie.get("source_root")),
            None,
        )
        evidence = {
            "root": movie.get("source_root"),
            "proof": root["proof"] if root and held else None,
            "files": [f["local_path"] for f in files],
            "ids": {"tmdb": tmdb, "imdb": movie.get("imdb_id") or ""},
        }
        translation = self._translation(snapshot, movie)
        payload = {
            "profile": translation,
            "title": movie["title"],
            "tmdb": tmdb,
            "library": library,
            "evidence": evidence,
            "monitored": bool(movie.get("monitored")),
            "held": held,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self.lock:
            old = self.db.execute(
                "SELECT digest, follow FROM arr_record WHERE source=? AND kind='movie' "
                "AND source_id=?",
                (app, str(movie["id"])),
            ).fetchone()
        follow = old["follow"] if old else ""
        if movie.get("monitored") and (not old or old["digest"] != digest or not follow):
            follow = self._follow(
                app, journal, movie, tmdb, library, held, bool(old and old["follow"]), translation
            )
        counts = journal["records"]
        with self.lock, self.db:
            if old is None:
                self.db.execute(
                    "INSERT INTO arr_record VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (app, "movie", str(movie["id"]), tmdb, movie["title"], library, follow,
                     json.dumps(evidence), digest, journal["run_id"], journal["run_id"],
                     self.clock()),
                )  # fmt: skip
                counts["created"] += 1
            elif old["digest"] == digest and old["follow"] == follow:
                self.db.execute(
                    "UPDATE arr_record SET run=? WHERE source=? AND kind='movie' AND source_id=?",
                    (journal["run_id"], app, str(movie["id"])),
                )
                counts["unchanged"] += 1
            else:
                self.db.execute(
                    "UPDATE arr_record SET tmdb=?, title=?, library=?, follow=?, evidence=?, "
                    "digest=?, run=?, updated=? WHERE source=? AND kind='movie' AND source_id=?",
                    (tmdb, movie["title"], library, follow, json.dumps(evidence), digest,
                     journal["run_id"], self.clock(), app, str(movie["id"])),
                )  # fmt: skip
                counts["updated"] += 1

    @staticmethod
    def _translation(snapshot: dict[str, Any], movie: dict[str, Any]) -> dict[str, Any]:
        """What the film's quality profile gives its follow: the ReleaseScore profile, the rules
        and the upgrade target; nothing when Radarr named no profile."""
        entry = next(
            (
                p
                for p in snapshot["preview"].get("profiles", [])
                if p["id"] == movie.get("quality_profile_id")
            ),
            None,
        )
        if entry is None:
            return {}
        return {
            "profile": entry["release_score"]["name"],
            "rules": entry["rules"],
            "upgrade": entry["upgrade_allowed"],
            "upgrade_to": entry["upgrade_to"],
        }

    def _follow(self, app, journal, movie, tmdb, library, held, ours, translation) -> str:
        """The film's follow: created once, never duplicated, its library kept (#247)."""
        existing = self.follows.by_tmdb(tmdb)
        if existing is None:
            body: dict[str, Any] = {
                "tmdb": tmdb,
                "title": movie["title"],
                "year": str(movie.get("year") or ""),
                "library": library,
            }
            if not self._taken(app):  # the Source still manages the film: inactive until takeover
                body["held_by"] = f"{app}:{journal['run_id']}"
            if held:  # the Library has not scanned this film yet: nothing is downloaded for it
                body["auto"] = False
            return str(self.follows.create({**body, **translation})["id"])
        if ours and (
            existing["library"] != library or any(existing[k] != v for k, v in translation.items())
        ):
            self.follows.update(existing["id"], {"library": library, **translation})
        elif library not in ("", "auto"):
            self.follows.remember_library("film", tmdb, library)
        return str(existing["id"])

    # -- Exclusions --------------------------------------------------------------------------

    def _exclusions(self, app: str, snapshot: dict[str, Any], journal: dict[str, Any]) -> None:
        run = journal["run_id"]
        for row in snapshot["exclusions"]:
            tmdb = row.get("tmdbId")
            key = f"exclusion:{row['id']}"
            if not tmdb:
                journal["outcomes"][key] = ["conflicted", "missing_tmdb_id"]
                continue
            with self.lock, self.db:
                self.db.execute(
                    "INSERT INTO arr_never_propose VALUES (?,?,?,?,?,?) ON CONFLICT(source, tmdb) "
                    "DO UPDATE SET title=excluded.title, year=excluded.year, run=excluded.run",
                    (app, str(tmdb), str(row.get("movieTitle") or ""),
                     str(row.get("movieYear") or ""), run, run),
                )  # fmt: skip
            journal["outcomes"][key] = ["imported", "never_propose"]
        self._save(journal)

    def never_proposed(self, tmdb: str) -> bool:
        with self.lock:
            return (
                self.db.execute(
                    "SELECT 1 FROM arr_never_propose WHERE tmdb=?", (str(tmdb),)
                ).fetchone()
                is not None
            )

    # -- Takeover ----------------------------------------------------------------------------

    def _disable_clients(self, source: ArrSource, journal: dict[str, Any]) -> None:
        for row in rows(source, "downloadclient"):
            if row.get("enable") is False or row["id"] in journal["disabled"]:
                continue
            source.disable_download_client(row)
            journal["disabled"].append(row["id"])
            self._save(journal)

    def _take_over(self, app: str, url: str, journal: dict[str, Any], how: str) -> None:
        at = self.clock()
        with self.lock:
            try:
                taken = json.loads(self.taken_path.read_text())
            except (OSError, ValueError):
                taken = {}
            taken[app] = {"url": url, "at": at, "how": how, "run": journal["run_id"]}
            atomic_private(self.taken_path, json.dumps(taken).encode())
        self.follows.release_holds(app)
        journal["takeover"] = {"at": at, "how": how, "run_id": journal["run_id"]}
        journal["status"] = "taken_over"
        self._save(journal)

    def watch(self) -> None:
        """Called from a background loop: a Source waiting for its takeover is probed every
        PROBE_EVERY seconds, and taken over once it has not answered STOPPED_AFTER times."""
        now = self.clock()
        for app in ("radarr",):
            waiting = [j for j in self._journals(app) if j["status"] == "waiting"]
            if not waiting or now - self._probed.get(app, -PROBE_EVERY) < PROBE_EVERY:
                continue
            self._probed[app] = now
            journal = waiting[-1]
            try:
                source = self.make_source(app)
            except ValueError:
                continue
            journal["last_probe"] = now
            journal["probe_failures"] = (
                0 if source.reachable() else journal.get("probe_failures", 0) + 1
            )
            if journal["probe_failures"] >= STOPPED_AFTER:
                url = self.connections.state().get(app, {}).get("url", source.base)
                self._take_over(app, url, journal, "stopped")
            else:
                self._save(journal)

    @staticmethod
    def _stop_hint(app: str, snapshot: dict[str, Any]) -> str:
        """How the Owner stops the Source: a Docker container is named by the host of the
        address it was connected with, when that is a bare service name."""
        host = urlsplit(snapshot["status"]["url"]).hostname or ""
        if snapshot["system"].get("isDocker") is True and re.fullmatch(r"[A-Za-z][\w-]*", host):
            if host.lower() != "localhost":
                return f"docker stop {host}"
        return f"Arrêtez {app.title()} depuis son service ou son application."

    def download_clients(self, app: App) -> list[dict[str, Any]]:
        """What the confirmation would disable: read live, nothing written."""
        return [
            {
                "id": row["id"],
                "name": row.get("name") or "",
                "implementation": row.get("implementation") or "",
                "enabled": row.get("enable") is not False,
            }
            for row in rows(self.make_source(app), "downloadclient")
        ]

    # -- The last screen ---------------------------------------------------------------------

    @staticmethod
    def _deletable(app: str, snapshot: dict[str, Any]) -> list[dict[str, str]]:
        system, name = snapshot["system"], app.title()
        instance = str(system.get("instanceName") or name)
        found = []
        if system.get("isDocker") is True:
            found.append(
                {"kind": "container", "label": f"The {instance} Docker container", "detail": ""}
            )
        else:
            found.append({"kind": "app", "label": f"the {name} app", "detail": ""})
        if system.get("appData"):
            found.append(
                {
                    "kind": "volume" if system.get("isDocker") is True else "folder",
                    "label": f"{name}'s configuration"
                    + (" volume" if system.get("isDocker") is True else " folder"),
                    "detail": str(system["appData"]),
                }
            )
        found.append(
            {
                "kind": "prowlarr_app",
                "label": f"{name} in Prowlarr's Apps",
                "detail": "Prowlarr, Settings, Apps: delete the entry for "
                f"{snapshot['status']['url']}.",
            }
        )
        return found
