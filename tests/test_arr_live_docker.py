"""The Sonarr/Radarr dry run against real Sonarr, Radarr and Transmission containers on the
topology of #236. Opt-in, run locally before a release, never in CI.

The topology: two disks (two directories standing in, `extdrivemovies` and `extdrive`), five
libraries (Movies and Kids animes for Radarr; Kids TV Show, Manga animes and TV Shows for Sonarr),
three of them fed from one category folder (`complete/tv-sonarr`), files imported by hardlink and
files imported by copy. The containers need Internet access: Radarr and Sonarr fetch the film and
series metadata themselves when a title is added.

    base=/windocs/claude/torrentlinker/arr-live
    mkdir -p $base/{extdrivemovies,extdrive} $base/config/{radarr,sonarr,transmission}
    docker run -d --rm --name tl-radarr -p 127.0.0.1:17878:7878 -e PUID=$(id -u) -e PGID=$(id -g) \\
        -v $base/config/radarr:/config -v $base/extdrivemovies:/data/extdrivemovies \\
        -v $base/extdrive:/data/extdrive lscr.io/linuxserver/radarr:latest
    docker run -d --rm --name tl-sonarr -p 127.0.0.1:18989:8989 -e PUID=$(id -u) -e PGID=$(id -g) \\
        -v $base/config/sonarr:/config -v $base/extdrivemovies:/data/extdrivemovies \\
        -v $base/extdrive:/data/extdrive lscr.io/linuxserver/sonarr:latest
    docker run -d --rm --name tl-transmission -p 127.0.0.1:19091:9091 -e PUID=$(id -u) \\
        -e PGID=$(id -g) -v $base/config/transmission:/config \\
        -v $base/extdrivemovies:/client/extdrivemovies -v $base/extdrive:/client/extdrive \\
        lscr.io/linuxserver/transmission:latest
    bridge_ip='{{.NetworkSettings.Networks.bridge.IPAddress}}'
    key() { sed -n 's:.*<ApiKey>\\(.*\\)</ApiKey>.*:\\1:p' $base/config/$1/config.xml; }
    TL_ARR_DATA=$base TL_ARR_RADARR=http://127.0.0.1:17878 TL_ARR_RADARR_KEY=$(key radarr) \\
    TL_ARR_SONARR=http://127.0.0.1:18989 TL_ARR_SONARR_KEY=$(key sonarr) \\
    TL_ARR_TRANSMISSION=http://127.0.0.1:19091 \\
    TL_ARR_TRANSMISSION_HOST=$(docker inspect -f "$bridge_ip" tl-transmission) \\
        .venv/bin/pytest tests/test_arr_live_docker.py
    docker stop tl-radarr tl-sonarr tl-transmission

The ports (17878, 18989, 19091) never collide with the usual 7878, 8989 and 9091 services. The data
folder $base is a place of the folder's owner to delete: the test only adds, to the throwaway
containers, titles, files and torrents, and removes its torrents (data kept) at the end. The
Sonarr and Radarr containers see the disks at /data/..., Transmission at /client/..., the way a
NAS or Docker volumes would. The live test uses TL_ARR_DATA, TL_ARR_RADARR(_KEY),
TL_ARR_SONARR(_KEY), TL_ARR_TRANSMISSION and TL_ARR_TRANSMISSION_HOST. With those unset,
only the fake twin runs. Nothing here reaches the user's own clients (8080, 8112, 9091).
"""

from __future__ import annotations

import os
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.torrents import make_torrent
from torrentlinker.arr_preview import preview
from torrentlinker.arr_sources import ArrSource
from torrentlinker.domain import Torrent
from torrentlinker.paths import PathMapping
from torrentlinker.transmission import TransmissionApi

ENV = {
    name: os.environ.get(name, "")
    for name in (
        "TL_ARR_DATA",
        "TL_ARR_RADARR",
        "TL_ARR_RADARR_KEY",
        "TL_ARR_SONARR",
        "TL_ARR_SONARR_KEY",
        "TL_ARR_TRANSMISSION",
        "TL_ARR_TRANSMISSION_HOST",
    )
}
LIVE = all(ENV.values())

# (app, disk, library folder, category folder, hardlinked, title, TMDb or TVDB id).
TOPOLOGY = [
    ("radarr", "extdrivemovies", "Movies", "radarr", True, "The Matrix", 603),
    ("radarr", "extdrive", "Kids animes", "radarr-kids", False, "Inception", 27205),
    ("sonarr", "extdrive", "Kids TV Show", "tv-sonarr", True, "Breaking Bad", 81189),
    ("sonarr", "extdrive", "Manga animes", "tv-sonarr", False, "Better Call Saul", 273181),
    ("sonarr", "extdrive", "TV Shows", "tv-sonarr", True, "The Wire", 79126),
]
DISKS = ("extdrivemovies", "extdrive")
FILE_SIZE = 32
# What the dry run reports per kind and bucket, for the titles and files above: the same for the
# fake twin and for the live containers. Queue, profiles and clients differ between instances.
EXPECTED = {
    "radarr": Counter({("movie", "imported"): 2, ("moviefile", "imported"): 2}),
    "sonarr": Counter({("series", "imported"): 3, ("episodefile", "imported"): 3}),
}
RELATIONS = {
    "radarr": {"hardlink", "independent_copy"},
    "sonarr": {"hardlink", "independent_copy"},
}
KINDS = {"movie", "moviefile", "series", "episodefile"}


def counts(result: dict) -> Counter:
    return Counter(
        (r["kind"], bucket)
        for bucket, rows in result["records"].items()
        for r in rows
        if r["kind"] in KINDS
    )


def relations(result: dict) -> set[str]:
    return {r["proof"]["relationship"] for r in result["roots"] if r["proof"]}


def the_setup(disks: list[Path], client) -> SimpleNamespace:  # type: ignore[no-untyped-def]
    profile = SimpleNamespace(id="transmission")
    settings = SimpleNamespace(
        library_folders=[],
        client_profiles=[profile],
        usenet_clients=[],
        path_mappings=[PathMapping(str(d), "/client/" + d.name) for d in disks],
    )

    def validate(value: str, directory: bool = False) -> Path:
        result = Path(value).resolve(strict=True)
        assert any(result.is_relative_to(d) for d in disks)
        return result

    return SimpleNamespace(
        roots=disks,
        settings=settings,
        secrets={},
        for_client=lambda _: SimpleNamespace(settings=settings, client=lambda: client),
        path_under_root=validate,
    )


class Inventory:
    """The fake twin of a live instance: the topology as Radarr and Sonarr report it."""

    def __init__(self, app: str, resources: dict) -> None:
        self.app, self.resources = app, resources

    def status(self, app: str) -> dict:
        return {"app": app, "version": "0", "instance_name": "Fake"}

    def request(self, method: str, resource: str, **params: int):  # type: ignore[no-untyped-def]
        assert method == "GET"
        records = self.resources[resource]
        if resource in {"history", "queue"}:
            size, page = params["pageSize"], params["page"]
            return {"totalRecords": len(records), "records": records[(page - 1) * size :][:size]}
        return [r for r in records if all(r.get(k) == v for k, v in params.items())]


class Client:
    def __init__(self, torrents: list[Torrent]) -> None:
        self.inventory = torrents

    def torrents(self, *, with_files: bool) -> list[Torrent]:
        return self.inventory

    def files(self, hash: str) -> dict[str, int]:
        return next(t.files for t in self.inventory if t.hash == hash)


def fake_instance(tmp_path: Path, app: str) -> tuple[SimpleNamespace, Inventory]:
    disks = [tmp_path / name for name in DISKS]
    movies = app == "radarr"
    resources: dict = {
        "rootfolder": [], "history": [], "queue": [], "downloadclient": [],
        "qualityprofile": [], "customformat": [], "movie": [], "moviefile": [],
        "series": [], "episode": [], "episodefile": [], "importlistexclusion": [],
        "exclusions": [],
    }  # fmt: skip
    torrents = []
    done = set()
    for number, (kind, disk, library, category, linked, title, ident) in enumerate(TOPOLOGY, 1):
        if kind != app:
            continue
        local = tmp_path / disk
        remote = f"/data/{disk}/{library}"
        folder = f"{title} ({number})"
        file = local / library / folder / "File.mkv"
        file.parent.mkdir(parents=True)
        file.write_bytes(bytes([number]) * FILE_SIZE)
        download = local / "complete" / category / f"{number}.mkv"
        download.parent.mkdir(parents=True, exist_ok=True)
        if linked:
            os.link(file, download)
        else:
            download.write_bytes(file.read_bytes())
        if remote not in done:
            resources["rootfolder"].append({"id": len(done) + 1, "path": remote})
            done.add(remote)
        path = f"{remote}/{folder}/File.mkv"
        hash_ = f"{number:038d}ab"
        event = {
            "id": number, "eventType": "downloadFolderImported", "downloadId": hash_.upper(),
            "data": {"importedPath": path},
        }  # fmt: skip
        if movies:
            resources["movie"].append(
                {"id": number, "title": title, "tmdbId": ident, "path": f"{remote}/{folder}"}
            )
            resources["moviefile"].append(
                {"id": number + 20, "movieId": number, "path": path, "size": FILE_SIZE}
            )
            event["movieId"] = number
        else:
            resources["series"].append(
                {"id": number, "title": title, "tvdbId": ident, "tmdbId": ident + 1000,
                 "path": f"{remote}/{folder}", "seasons": []}
            )  # fmt: skip
            resources["episodefile"].append(
                {"id": number + 20, "seriesId": number, "path": path, "size": FILE_SIZE}
            )
            event["seriesId"] = number
        resources["history"].append(event)
        torrents.append(
            Torrent(
                hash_,
                title,
                Path("/client") / local.name,
                {str(download.relative_to(local)): FILE_SIZE},
            )  # fmt: skip
        )
    return the_setup(disks, Client(torrents)), Inventory(app, resources)


@pytest.mark.parametrize("app", ["radarr", "sonarr"])
def test_the_fake_twin_reports_the_counts_the_live_containers_must_report(tmp_path, app):
    setup, source = fake_instance(tmp_path, app)
    result = preview(setup, source, app)
    assert counts(result) == EXPECTED[app]
    assert relations(result) == RELATIONS[app]


QUALITY = {"quality": {"id": 7, "name": "Bluray-1080p"}, "revision": {"version": 1}}


class Live:
    """One real container, written to like its own web page: only this test does."""

    def __init__(self, base: str, key: str) -> None:
        self.http = httpx.Client(base_url=base + "/api/v3", headers={"X-Api-Key": key}, timeout=60)

    def call(self, method: str, resource: str, **kwargs):  # type: ignore[no-untyped-def]
        reply = self.http.request(method, resource, **kwargs)
        reply.raise_for_status()
        return reply.json() if reply.content else None

    def wait(self, what: str, look, seconds: int = 120):  # type: ignore[no-untyped-def]
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if found := look():
                return found
            time.sleep(2)
        raise AssertionError(f"{what} did not happen within {seconds} s")

    def command(self, **body) -> None:  # type: ignore[no-untyped-def]
        sent = self.call("POST", "command", json=body)
        self.wait(
            body["name"],
            lambda: self.call("GET", f"command/{sent['id']}")["status"] == "completed",
        )


def seed(live: Live, app: str, data: Path, transmission: TransmissionApi) -> None:
    """Each title is downloaded by Transmission into its category folder, then imported by the
    app, by hardlink or by copy, into its library: what Sonarr and Radarr do for a user."""
    profile = live.call("GET", "qualityprofile")[0]["id"]
    movies = app == "radarr"
    # Manual imports retain the hash only when the app has tracked this torrent.
    # Disable automatic imports so this test chooses the title and copy settings.
    host = ENV["TL_ARR_TRANSMISSION_HOST"]
    config = live.call("GET", "config/downloadclient")
    live.call(
        "PUT",
        f"config/downloadclient/{config['id']}",
        json={**config, "enableCompletedDownloadHandling": False},
    )
    schema = next(
        entry
        for entry in live.call("GET", "downloadclient/schema")
        if entry["implementation"] == "Transmission"
    )
    fields = {field["name"]: field for field in schema["fields"]}
    fields["host"]["value"] = host
    fields["movieCategory" if movies else "tvCategory"]["value"] = "tl-arr-live"
    live.call(
        "POST",
        "downloadclient",
        json={
            **schema,
            "name": "Fixture Transmission",
            "enable": True,
            "removeCompletedDownloads": False,
            "removeFailedDownloads": False,
        },
    )
    live.call(
        "POST",
        "remotepathmapping",
        json={
            "host": host,
            "remotePath": "/client/",
            "localPath": "/data/",
        },
    )
    for number, (kind, disk, library, category, linked, title, ident) in enumerate(TOPOLOGY, 1):
        if kind != app:
            continue
        root = f"/data/{disk}/{library}"
        (data / disk / library).mkdir(parents=True, exist_ok=True)
        live.call("POST", "rootfolder", json={"path": root})
        config = live.call("GET", "config/mediamanagement")
        live.call(
            "PUT",
            f"config/mediamanagement/{config['id']}",
            json={**config, "copyUsingHardlinks": linked},
        )
        folder = data / disk / "complete" / category / f"{title} ({number})"
        folder.mkdir(parents=True)
        name = f"{title} (2020).mkv" if movies else f"{title} - S01E01.mkv"
        (folder / name).write_bytes(bytes([number]) * FILE_SIZE)
        hash_ = transmission.download(
            make_torrent(folder), f"/client/{disk}/complete/{category}", ["tl-arr-live"]
        )
        live.wait(
            "the torrent to be checked",
            lambda hash_=hash_: next(
                (
                    t.progress == 1
                    for t in transmission.torrents(with_files=False)
                    if t.hash == hash_
                ),
                False,
            ),
        )
        live.command(name="RefreshMonitoredDownloads")
        download = f"/data/{disk}/complete/{category}/{folder.name}/{name}"
        if movies:
            movie = live.call(
                "POST",
                "movie",
                json={
                    "title": title, "tmdbId": ident, "qualityProfileId": profile,
                    "rootFolderPath": root, "monitored": False,
                    "addOptions": {"searchForMovie": False},
                },
            )  # fmt: skip
            live.command(
                name="ManualImport",
                importMode="copy",
                files=[
                    {"path": download, "movieId": movie["id"], "quality": QUALITY,
                     "languages": [{"id": 1, "name": "English"}], "downloadId": hash_.upper()}
                ],
            )  # fmt: skip
        else:
            series = live.call(
                "POST",
                "series",
                json={
                    "title": title, "tvdbId": ident, "qualityProfileId": profile,
                    "rootFolderPath": root, "monitored": False, "seasonFolder": True,
                    "addOptions": {"searchForMissingEpisodes": False},
                },
            )  # fmt: skip
            [episode] = live.wait(
                "the episodes of the series",
                lambda series=series: [
                    e
                    for e in live.call("GET", "episode", params={"seriesId": series["id"]})
                    if (e["seasonNumber"], e["episodeNumber"]) == (1, 1)
                ],
            )
            live.command(
                name="ManualImport",
                importMode="copy",
                files=[
                    {"path": download, "seriesId": series["id"], "episodeIds": [episode["id"]],
                     "quality": QUALITY, "languages": [{"id": 1, "name": "English"}],
                     "downloadId": hash_.upper()}
                ],
            )  # fmt: skip


@pytest.fixture
def data() -> Path:
    if not LIVE:
        pytest.skip(
            "set TL_ARR_DATA, TL_ARR_RADARR(_KEY), TL_ARR_SONARR(_KEY), TL_ARR_TRANSMISSION"
        )
    path = Path(ENV["TL_ARR_DATA"])
    for disk in DISKS:
        (path / disk).mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def transmission():  # type: ignore[no-untyped-def]
    if not LIVE:
        pytest.skip("set TL_ARR_TRANSMISSION")
    api = TransmissionApi(ENV["TL_ARR_TRANSMISSION"])
    api.turn_off_partial_names()
    yield api
    for torrent in api.torrents(with_files=False):
        if "tl-arr-live" in torrent.tags:
            api.remove(torrent.hash)


@pytest.mark.parametrize("app", ["radarr", "sonarr"])
def test_the_dry_run_on_live_containers_gives_the_fake_twins_counts(app, data, transmission):
    seed(
        Live(ENV[f"TL_ARR_{app.upper()}"], ENV[f"TL_ARR_{app.upper()}_KEY"]),
        app,
        data,
        transmission,
    )
    disks = [data / name for name in DISKS]
    setup = the_setup(disks, transmission)
    before = sorted((p, p.stat().st_ino) for d in disks for p in d.rglob("*.mkv"))
    source = ArrSource(ENV[f"TL_ARR_{app.upper()}"], ENV[f"TL_ARR_{app.upper()}_KEY"])
    result = preview(setup, source, app)
    assert counts(result) == EXPECTED[app], result["records"]
    assert relations(result) == RELATIONS[app]
    assert sorted((p, p.stat().st_ino) for d in disks for p in d.rglob("*.mkv")) == before
