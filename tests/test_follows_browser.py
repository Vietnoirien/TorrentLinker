"""Opt-in browser coverage of the Owner's film follows (#245, #246): the Suivre switch on a film's
panel and under a search (« Sur TMDb »), and the Suivis tab of the RSS page with its header. The
Indexers, TMDb, posters and the client are fakes; nothing reaches a real service."""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path

import httpx
import pytest

from tests.film_support import seed_index
from tests.shell_support import shell_navigate, wait_for_server
from tests.test_follows import (
    GB,
    KEY,
    DownloadingClient,
    FakeTmdb,
    Indexers,
    item,
)
from tests.test_send import release
from torrentlinker import net
from torrentlinker.config import IndexerSettings
from torrentlinker.domain import Torrent
from torrentlinker.torrent_meta import read_torrent

pytestmark = pytest.mark.skipif(os.getenv("TL_WEB_BROWSER") != "1", reason="opt-in browser test")

SHOTS = Path(os.environ.get("TL_SHOTS", "")) if os.environ.get("TL_SHOTS") else None
DUNE, FURIOSA, MICKEY, ANATOMIE = "693134", "786892", "696506", "915935"
DOOMSDAY, SECRET_WARS, SPIDER = "1003596", "1003598", "969681"
MONTE = "1084736"


class Films(FakeTmdb):
    FILMS = {
        **FakeTmdb.FILMS,
        DOOMSDAY: ("Avengers : Doomsday", "Avengers: Doomsday", "2026-12-18", "tt2", 150),
        SECRET_WARS: ("Avengers : Secret Wars", "Avengers: Secret Wars", "2027-12-17", "tt3", 150),
    }


def poster(url: str):
    """A coloured poster carrying the film's number, instead of one downloaded from TMDb."""
    from io import BytesIO

    from PIL import Image, ImageDraw

    seed = sum(ord(c) for c in url)
    image = Image.new(
        "RGB", (300, 450), (40 + seed * 7 % 120, 50 + seed * 13 % 100, 120 + seed % 100)
    )
    ImageDraw.Draw(image).text((20, 200), url.rsplit("/", 1)[-1][:14], fill=(255, 255, 255))
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), "image/png"


@pytest.fixture
def served(tmp_path, monkeypatch):
    import uvicorn

    from torrentlinker.web.app import create_app

    data = release(tmp_path)
    infohash = read_torrent(data).infohash
    indexers = Indexers(data)
    monkeypatch.setattr(
        net, "client", lambda **kw: httpx.Client(transport=httpx.MockTransport(indexers.handler))
    )
    monkeypatch.setattr("torrentlinker.assistant.images.fetch_image", poster)
    root = tmp_path / "media"
    root.mkdir()
    (root / "existing.epub").write_bytes(b"book")
    client = DownloadingClient()
    client.by_hash["a" * 40] = Torrent(
        "a" * 40, "Existing", Path("/downloads"), files={"existing.epub": 4}
    )
    app = create_app(
        tmp_path / "config",
        password="test-password-long",
        connector=lambda *a: client,
        roots=(root,),
        monitor_verifications=False,
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for_server(server, thread)
    base = f"http://127.0.0.1:{port}/"
    try:
        api = httpx.Client(base_url=base, headers={"X-TorrentLinker": "1"})
        assert api.post("/api/login", json={"password": "test-password-long"}).is_success
        api.post("/api/setup/client", json={"client": "qbittorrent", "host": "https://b.example"})
        assert api.post(
            "/api/setup/indexer", json={"url": "https://c411.org/api", "api_key": "c411-key"}
        ).is_success
        api.post(
            "/api/setup/folder",
            json={"local": str(root), "client_path": "/downloads", "purpose": "download"},
        )
        library = root / "Films"
        library.mkdir()
        assert api.post(
            "/api/setup/folder",
            json={"local": str(library), "client_path": "/films", "purpose": "library"},
        ).is_success
        service = app.state.agent_service
        service.setup.settings.indexers.append(
            IndexerSettings(
                url="https://nebula.example/api", id="nebula", name="Nebula", source="prowlarr"
            )
        )
        service.setup.secrets.update({"indexer-key-nebula": KEY, "tmdb-api-key": "tmdb"})
        service.media.tmdb_client = lambda key: Films()
        yield app, base, service, indexers, infohash, library
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def until(condition, timeout=10.0):
    """Wait for a server-side effect of a click."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("The page did not make the follow change in time.")


def shot(page, name):
    if SHOTS:
        for frame in page.frames:  # the toasts of other calls and the fade of a new panel
            frame.evaluate("document.querySelectorAll('.tl-toasts > *').forEach(n => n.remove())")
        page.wait_for_timeout(800)
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SHOTS / f"{name}.png"))


def seed_follows(service, indexers, infohash, library):
    """Dune in the library, Furiosa and Mickey 17 found, Anatomie sent, two films waiting."""
    media, follows = service.media, service.feed_control.follows
    with media.db:
        media.db.execute(
            "INSERT INTO media_items VALUES (?,?,?,?,?,?,?,?)",
            (
                "lib-dune", "default", str(library / "Dune (2024)" / "dune.mkv"), str(library),
                12 * GB, 0, 1,
                json.dumps(
                    {
                        "kind": "video", "title": "Dune : Deuxième partie", "year": "2024",
                        "tmdb_id": DUNE, "duration": 9960, "language": "VF",
                        "genre": "Science-fiction",
                        "description": "Paul Atréides s’unit aux Fremen.", "release": "Dune.2024",
                        "content_id": "c-dune", "series": "",
                    }
                ),
            ),
        )  # fmt: skip
    with media.db:
        media.db.execute(
            "INSERT INTO media_items VALUES (?,?,?,?,?,?,?,?)",
            (
                "lib-amelie", "default", str(library / "Amelie (2001)" / "amelie.mkv"),
                str(library), 9 * GB, 0, 0,
                json.dumps(
                    {
                        "kind": "video", "title": "Le Fabuleux Destin d’Amélie Poulain",
                        "year": "2001", "tmdb_id": "194", "duration": 7320, "language": "VF",
                        "genre": "Comédie, Romance", "release": "Amelie.2001",
                        "description": "Une serveuse de Montmartre change la vie des autres.",
                        "content_id": "c-amelie", "series": "",
                    }
                ),
            ),
        )  # fmt: skip
    seed_index(
        media,
        {
            FURIOSA: ("Furiosa : Une saga Mad Max", "Furiosa", "2024", ["Action"], "12", 148),
            MONTE: ("Le Comte de Monte-Cristo", "The Count", "2024", ["Aventure"], "12", 178),
        },
        [
            ("c411", "f" * 40, "Furiosa.A.Mad.Max.Saga.2024.MULTi.1080p.BluRay.x264-TEAM",
             11 * GB, 120, FURIOSA),
            ("c411", "e" * 40, "Le.Comte.de.Monte-Cristo.2024.FRENCH.1080p.WEB.H264-FW",
             8 * GB, 190, MONTE),
        ],
        poster=False,
    )  # fmt: skip
    follows.create({"tmdb": DUNE})
    for tmdb, delay in ((FURIOSA, 0), (MICKEY, 0), (ANATOMIE, 0), (DOOMSDAY, 0), (SPIDER, 0)):
        follows.create({"tmdb": tmdb, "delay": delay})
    indexers.items["nebula.example"] = [
        item(
            "Mickey.17.2025.MULTi.1080p.WEB.H264-NTb", "b" * 40, indexers.url(),
            size=int(6.8 * GB), seeders=64, tmdb=MICKEY,
        ),
        item(
            "Anatomie.d.une.chute.2023.FRENCH.1080p.WEB.x264-FW", infohash, indexers.url(),
            size=int(5.1 * GB), seeders=77, tmdb=ANATOMIE,
        ),
    ]  # fmt: skip
    for row in follows._rows():
        follows.refresh(row["id"], live=True, force=True)
    anatomie = next(r for r in follows._rows() if r["tmdb"] == ANATOMIE)
    follows._mark_sent(anatomie, anatomie["found"], auto=True)


def test_suivre_on_the_film_panels_under_a_search_and_the_suivis_tab(served):
    from playwright.sync_api import expect, sync_playwright

    app, base, service, indexers, infohash, library = served
    seed_follows(service, indexers, infohash, library)
    follows = service.feed_control.follows
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1020}, locale="fr-FR")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base)
        page.locator("#login-password").fill("test-password-long")
        page.locator("#login-form button").click()

        # -- Médias: the Suivre switch on a Tracker Film, and « Sur TMDb » under a search --------
        shell_navigate(page, "media")
        frame = page.frame_locator("#media-frame")
        frame.locator("#media-search").fill("avengers")
        section = frame.locator(".follows-tmdb")
        expect(section.get_by_role("heading", name="Sur TMDb")).to_be_visible(timeout=15000)
        expect(section.locator(".media-row-card")).to_have_count(2)
        expect(section.locator(".media-poster-badge.followed")).to_have_text("Suivi")  # Doomsday
        expect(section.get_by_text("Pas encore sorti")).to_have_count(1)  # Secret Wars
        section.locator(".media-row-card", has_text="Secret Wars").click()
        feature = frame.locator("#media-feature")
        switch = feature.get_by_role("switch", name="Suivre")
        expect(switch).to_have_attribute("aria-checked", "false")
        shot(page, "D1-B-tmdb")
        switch.click()
        expect(switch).to_have_attribute("aria-checked", "true")
        until(lambda: any(f["tmdb"] == SECRET_WARS for f in follows._rows()))
        followed = next(f for f in follows._rows() if f["tmdb"] == SECRET_WARS)
        assert (
            followed["library"] == "auto" and followed["delay"] == 0 and followed["profile"] == ""
        )
        switch.click()  # off again: the follow is gone
        expect(switch).to_have_attribute("aria-checked", "false")
        until(lambda: not any(f["tmdb"] == SECRET_WARS for f in follows._rows()))

        # -- the library film's panel ----------------------------------------------------------
        frame.locator("#media-search").fill("dune")
        expect(frame.locator("#media-feature h2")).to_have_text(
            "Dune : Deuxième partie", timeout=15000
        )
        expect(
            frame.locator("#media-feature").get_by_role("switch", name="Suivre")
        ).to_have_attribute("aria-checked", "true")  # Dune is followed, and in the library
        frame.locator("#media-search").fill("amélie")
        expect(frame.locator("#media-feature h2")).to_have_text(
            "Le Fabuleux Destin d’Amélie Poulain", timeout=15000
        )
        library_switch = frame.locator("#media-feature").get_by_role("switch", name="Suivre")
        expect(library_switch).to_have_attribute("aria-checked", "false")
        shot(page, "D1-B-bibliotheque")
        library_switch.click()
        until(lambda: any(f["tmdb"] == "194" for f in follows._rows()))
        assert (
            follows.follow(next(f["id"] for f in follows._rows() if f["tmdb"] == "194"))["state"]
            == "library"
        )

        # -- the Tracker Film's panel -------------------------------------------------------------
        frame.locator("#media-search").fill("")
        page.goto(base + "#/media/video/tracker")
        card = frame.locator(".media-row-card", has_text="Monte-Cristo").first
        expect(card).to_be_visible(timeout=20000)
        card.click()
        expect(
            frame.locator("#media-feature").get_by_role("switch", name="Suivre")
        ).to_have_attribute("aria-checked", "false")
        shot(page, "D1-B-film-tracker")

        # -- RSS > Suivis -----------------------------------------------------------------------
        shell_navigate(page, "feeds")
        rss = page.frame_locator("#feeds-frame")
        rss.get_by_role("tab", name="Suivis").click()
        rows = rss.locator("#follows-body tbody tr")
        expect(rows).to_have_count(7, timeout=15000)
        expect(rss.locator("#follows-body").get_by_text("Trouvé – à valider")).to_have_count(2)
        expect(rss.get_by_role("tab", name="Suivis")).to_contain_text("2")
        shot(page, "D2-A-suivis")
        rss.get_by_role("button", name="Plus d’infos").last.hover()
        shot(page, "D3-B-entete-rss-info")
        rss.locator(".follow-global .follow-limits input").first.fill("80")
        rss.locator(".follow-global .follow-limits input").first.dispatch_event("change")
        until(lambda: follows.settings()["daily_gb"] == 80)
        rss.get_by_role("switch", name="Télécharger automatiquement").click()
        until(lambda: follows.settings()["auto"] is True)
        shot(page, "D3-B-entete-rss")
        rss.get_by_role("button", name="À valider").click()
        expect(rows).to_have_count(2)
        # Ignorer: the Mickey 17 release is remembered and the row leaves « À valider ».
        mickey = rows.filter(has_text="Mickey 17")
        mickey.get_by_role("button", name="Ignorer").click()
        expect(rows).to_have_count(1)
        # ⋯ > Modifier…: the sheet carries the library, the delay and the profile.
        rows.first.get_by_role("button", name="Plus").click()
        rss.get_by_role("menuitem", name="Modifier…").click()
        dialog = rss.locator("dialog.follow-dialog")
        expect(dialog).to_be_visible()
        dialog.locator("select").nth(1).select_option("360")
        shot(page, "D2-A-modifier")
        dialog.get_by_role("button", name="Enregistrer").click()
        until(lambda: next(f for f in follows._rows() if f["tmdb"] == FURIOSA)["delay"] == 360)
        assert errors == []
        browser.close()
