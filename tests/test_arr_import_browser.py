"""Opt-in browser coverage of the Radarr import (#256, ADR-0036): the Importer button, the takeover
choice and its confirmation, the sheet that follows the run, and the held follows of Suivis. Radarr
is a fake at the network edge, as in tests/test_arr_import.py; qBittorrent, TMDb and the Indexers
are the fakes of the follows tests. Nothing reaches a real client, Radarr or tracker."""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest

from tests.shell_support import shell_navigate, wait_for_server
from tests.test_arr_import import HASH, KEY, SIZE, Radarr
from tests.test_follows import KEY as INDEXER_KEY
from tests.test_follows import DownloadingClient, FakeTmdb, Indexers
from tests.test_send import release
from torrentlinker import net
from torrentlinker.arr_import import PROBE_EVERY, STOPPED_AFTER
from torrentlinker.config import IndexerSettings
from torrentlinker.domain import Torrent

pytestmark = pytest.mark.skipif(os.getenv("TL_WEB_BROWSER") != "1", reason="opt-in browser test")

SHOTS = Path(os.environ.get("TL_SHOTS", "")) if os.environ.get("TL_SHOTS") else None
URL = "http://radarr:7878"


class GatedRadarr(Radarr):
    """The fake Radarr, which can hold one read back so that the run stays « en cours »."""

    def __init__(self, root: str):
        super().__init__(root)
        self.gate: threading.Event | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.gate is not None and request.url.path.endswith("/exclusions"):
            self.gate.wait(30)
        return super().handler(request)


@pytest.fixture
def served(tmp_path, monkeypatch):
    import uvicorn

    from torrentlinker.web.app import create_app

    indexers = Indexers(release(tmp_path))
    root = tmp_path / "media"
    root.mkdir()
    fake = GatedRadarr("/data/" + root.name)

    def route(request):
        if request.url.host == "radarr":
            return fake.handler(request)
        return indexers.handler(request)

    monkeypatch.setattr(
        net, "client", lambda **kw: httpx.Client(transport=httpx.MockTransport(route))
    )
    client = DownloadingClient()
    client.by_hash[HASH] = Torrent(
        HASH, "Dune", Path("/downloads"), files={"Dune (2024)/Dune.mkv": SIZE}
    )
    film = root / "Dune (2024)" / "Dune.mkv"
    film.parent.mkdir()
    film.write_bytes(b"d" * SIZE)
    (root / "Furiosa (2024)").mkdir()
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
    try:
        api = httpx.Client(base_url=f"http://127.0.0.1:{port}/", headers={"X-TorrentLinker": "1"})
        assert api.post("/api/login", json={"password": "test-password-long"}).is_success
        api.post("/api/setup/client", json={"client": "qbittorrent", "host": "https://b.example"})
        assert api.post(
            "/api/setup/indexer", json={"url": "https://c411.org/api", "api_key": "c411-key"}
        ).is_success
        api.post(
            "/api/setup/folder",
            json={"local": str(root), "client_path": "/downloads", "purpose": "download"},
        )
        service = app.state.agent_service
        service.setup.settings.indexers.append(
            IndexerSettings(
                url="https://nebula.example/api", id="nebula", name="Nebula", source="prowlarr"
            )
        )
        service.setup.secrets.update({"indexer-key-nebula": INDEXER_KEY, "tmdb-api-key": "tmdb"})
        service.media.tmdb_client = lambda key: FakeTmdb()
        service.feed_control.follows.libraries = lambda: [{"path": str(root), "kind": "films"}]
        assert api.post("/api/arr/radarr/connect", json={"url": URL, "api_key": KEY}).is_success
        yield app, f"http://127.0.0.1:{port}/", fake
    finally:
        if fake.gate:
            fake.gate.set()
        server.should_exit = True
        thread.join(timeout=10)


def shot(page, name):
    if SHOTS:
        for frame in page.frames:
            frame.evaluate("document.querySelectorAll('.tl-toasts > *').forEach(n => n.remove())")
        page.wait_for_timeout(800)
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SHOTS / f"{name}.png"))


def open_radarr(page, base):
    page.goto(base)
    page.locator("#login-password").fill("test-password-long")
    page.locator("#login-form button").click()
    shell_navigate(page, "setup")
    panel = page.frame_locator("#settings-frame")
    panel.get_by_role("tab", name="Sonarr / Radarr", exact=True).click(timeout=5000)
    return panel


def dry_run(panel):
    radarr = panel.locator(".settings-card", has_text="Adresse").nth(1)
    radarr.get_by_role("button", name="Simuler l’importation").click()
    importer = radarr.get_by_role("button", name="Importer", exact=True)
    importer.wait_for(timeout=15000)
    return radarr, importer


def stop_radarr(app, fake):
    """Radarr stops answering: the watcher counts the missed probes, as it does every 5 minutes."""
    now = [time.time() + 5_000]
    importer = app.state.arr_import
    importer.clock = lambda: now[0]
    fake.up = False
    for _ in range(STOPPED_AFTER):
        now[0] += PROBE_EVERY
        importer.watch()


def test_import_waits_for_radarr_to_stop_then_hands_over(served):
    from playwright.sync_api import expect, sync_playwright

    app, base, fake = served
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1020}, locale="fr-FR")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        panel = open_radarr(page, base)
        radarr, importer = dry_run(panel)
        expect(radarr.get_by_label("Attendre l’arrêt de Radarr")).to_be_checked()
        radarr.locator(".ai-flow").evaluate("e => e.scrollIntoView({block: 'center'})")
        shot(page, "B-ready")

        fake.gate = threading.Event()  # hold the run « en cours »
        importer.click()
        sheet = panel.locator("dialog.ai-sheet")
        expect(sheet).to_be_visible()
        expect(sheet.get_by_text("Import en cours").first).to_be_visible()
        expect(sheet.locator(".ai-badge")).to_have_text("En cours")
        shot(page, "B-running")
        fake.gate.set()

        expect(sheet.locator(".ai-badge")).to_have_text(
            "En attente de l’arrêt de Radarr", timeout=15000
        )
        app.state.arr_import.watch()  # the 5-minute probe: Radarr answered
        expect(sheet.get_by_text("Radarr répond encore · vérifié il y a")).to_be_visible(
            timeout=15000
        )
        # The stop hint of the run: a docker command in a code chip with its Copier button.
        expect(sheet.locator(".ai-hint code")).to_have_text("docker stop radarr")
        expect(sheet.locator(".ai-hint").get_by_role("button", name="Copier")).to_be_visible()
        expect(sheet.locator(".ai-b-imported strong")).not_to_have_text("0")
        assert fake.writes == []
        shot(page, "B-waiting")
        sheet.get_by_role("button", name="Fermer").click()
        card = radarr.locator(".ai-summary")
        expect(card).to_contain_text("Import de Radarr")
        expect(card).to_contain_text("En attente de l’arrêt de Radarr")

        # Suivis: the imported follows start when Radarr stops, and cannot be forced before.
        shell_navigate(page, "feeds")
        rss = page.frame_locator("#feeds-frame")
        rss.get_by_role("tab", name="Suivis").click()
        rows = rss.locator("#follows-body tbody tr")
        expect(rows.first).to_be_visible(timeout=15000)
        dune = rows.filter(has_text="Dune")
        expect(dune.locator(".follow-state")).to_have_text("Démarre quand Radarr s’arrête")
        expect(rss.locator("#follows-body thead th").first).to_have_text("Film")
        shot(page, "B-suivis-held")
        dune.get_by_role("button", name="Plus").click()
        search = rss.get_by_role("menuitem", name="Chercher maintenant")
        expect(search).to_be_disabled()
        expect(search).to_have_attribute("title", "Démarre quand Radarr s’arrête")
        shot(page, "B-suivis-held-menu")

        stop_radarr(app, fake)
        shell_navigate(page, "setup")
        panel = page.frame_locator("#settings-frame")
        panel.get_by_role("tab", name="Sonarr / Radarr", exact=True).click()
        card = panel.locator(".ai-summary")
        expect(card).to_contain_text("Terminé", timeout=15000)
        card.get_by_role("button", name="Voir l’import").click()
        sheet = panel.locator("dialog.ai-sheet")
        expect(sheet.get_by_text("TorrentLinker a pris la main")).to_be_visible()
        expect(sheet.locator(".ai-delete li")).to_have_count(3)
        expect(sheet.locator(".ai-delete")).to_contain_text("/config")
        shot(page, "B-done")
        assert fake.writes == [] and errors == []
        browser.close()


def test_disabling_the_clients_lists_them_and_sends_exactly_the_confirmed_write(served):
    from playwright.sync_api import expect, sync_playwright

    app, base, fake = served
    fake.allow_write = True
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 1020}, locale="fr-FR")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        panel = open_radarr(page, base)
        radarr, importer = dry_run(panel)
        radarr.get_by_label("Désactiver les clients de Radarr maintenant").check()
        importer.click()
        dialog = panel.locator("dialog.ai-confirm")
        expect(dialog).to_be_visible()
        expect(importer).to_be_enabled()
        expect(importer).to_have_text("Importer")
        # Only the enabled clients are listed: qBittorrent, not the disabled Usenet one.
        expect(dialog.locator(".ai-clients li")).to_have_count(1)
        expect(dialog.locator(".ai-clients li")).to_contain_text("qBittorrent")
        expect(dialog.locator(".ai-clients")).not_to_contain_text("Usenet")
        shot(page, "B-confirm")
        dialog.get_by_role("button", name="Annuler").click()
        page.wait_for_timeout(500)
        assert fake.writes == [] and not any(m != "GET" for m, _ in fake.requests)
        assert app.state.arr_import.status("radarr") == {}

        importer.click()
        panel.locator("dialog.ai-confirm").get_by_role(
            "button", name="Désactiver les clients"
        ).click()
        sheet = panel.locator("dialog.ai-sheet")
        expect(sheet.get_by_text("TorrentLinker a pris la main")).to_be_visible(timeout=15000)
        expect(
            sheet.get_by_text("Les clients de Radarr ont été désactivés à l’import.")
        ).to_be_visible()
        assert [w[0] for w in fake.writes] == ["downloadclient/1"]
        assert [m for m, _ in fake.requests if m != "GET"] == ["PUT"]
        assert json.loads(json.dumps(fake.writes[0][1]))["enable"] is False
        assert errors == []
        browser.close()
