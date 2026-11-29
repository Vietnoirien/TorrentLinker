"""Request approval against a seeded local catalogue and controlled capacity measurements."""

import os
import socket
import threading

import pytest

from tests.film_support import seed_index
from tests.shell_support import shell_navigate
from tests.test_web_plan_execution import prepared
from torrentlinker.accounts import Caps, Permission
from torrentlinker.member_requests import FilmAsk
from torrentlinker.web.app import create_app

pytestmark = pytest.mark.skipif(os.getenv("TL_WEB_BROWSER") != "1", reason="opt-in browser test")
GB = 1024**3


def test_comparison_updates_three_budgets_and_member_filter(tmp_path):
    import uvicorn
    from playwright.sync_api import expect, sync_playwright

    config, setup, _, _ = prepared(tmp_path)
    app = create_app(
        config, password="test-password-long", members_enabled=True, service_override=setup
    )
    seed_index(
        app.state.agent_service.media,
        {"1": ("Dune", "Dune", "2021", ["SF"], "12", 155)},
        [
            ("c411", "a" * 40, "Dune.2021.1080p", 4 * GB, 30, "1"),
            ("tr4ker", "b" * 40, "Dune.2021.2160p", 12 * GB, 5, "1"),
        ],
        poster=False,
    )
    ids = {}
    for name in ("Lea", "Hugo", "Zoe"):
        account = app.state.accounts.create(name, name.lower(), {Permission.REQUEST})
        ids[name] = account
        if name != "Zoe":
            app.state.requests.ask_film(account, FilmAsk("tmdb-1", "Dune", "2021", 8 * GB))
            app.state.accounts.set_caps(account, Caps(requests_per_week=2, bytes_per_week=6 * GB))
    app.state.request_approval.refresh = lambda requests: None
    app.state.request_approval.margin = lambda pending, client_id="": {
        "capacity": 3 * GB,
        "downloading": 0,
        "pending": pending,
        "stale": True,
    }

    def snapshot(client_id="", category=None, destination_id=""):
        disks = [
            {
                "id": id,
                "folders": ["/" + id],
                "available_bytes": free,
                "total_bytes": 20 * GB,
                "free_bytes": free,
                "reserved_bytes": 0,
                "margin_bytes": 0,
                "source": "fixture",
                "stale": False,
            }
            for id, free in (("movies", 10 * GB), ("archive", 20 * GB))
        ]
        return {
            "clients": [{"id": "default", "name": "Local"}],
            "client_id": "default",
            "selected_id": destination_id or "movies",
            "destinations": [
                {
                    "id": d["id"],
                    "disk_id": d["id"],
                    "client_path": d["folders"][0],
                    "local_path": d["folders"][0],
                    "verified": True,
                }
                for d in disks
            ],
            "disks": disks,
            "available_bytes": 30 * GB,
            "total_bytes": 40 * GB,
            "transfers": [],
        }

    app.state.request_storage.snapshot = snapshot

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 960}, locale="en-US")
                page.add_init_script("localStorage.setItem('tl-language','en')")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{listener.getsockname()[1]}/")
                page.get_by_role("button", name="I am the owner").click()
                page.get_by_label("Server password").fill("test-password-long")
                page.locator("#login-form button.primary").click()
                shell_navigate(page, "requests")
                panel = page.locator(".request-inspector")
                expect(panel).to_contain_text("Synopsis de Dune")
                panel.get_by_role("radio", name="Dune.2021.1080p").check()
                warnings = page.locator(".request-impact .request-warning")
                expect(warnings).to_have_count(1)
                expect(warnings).to_contain_text("C411")
                expect(page.locator("#request-capacity")).to_contain_text("stale")
                panel.get_by_role("radio", name="Dune.2021.2160p").check()
                expect(warnings).to_have_count(1)
                expect(warnings).to_contain_text("Destination")
                expect(panel.locator(".request-impact")).to_contain_text("Member charge 4.0 Go")
                page.get_by_label("Destination", exact=True).select_option("archive")
                expect(warnings).to_have_count(0)
                expect(panel.locator(".request-impact")).to_contain_text("8.0 Go")
                page.get_by_role("button", name="Zoe", exact=False).click()
                expect(page.get_by_text("No Requests here.")).to_be_visible()
                for name in ("Lea", "Hugo"):
                    page.locator(".request-member").filter(has_text=name).click()
                    expect(panel).to_contain_text("Dune")
                page.set_viewport_size({"width": 390, "height": 844})
                expect(page.locator(".request-row")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                # Match an unquoted Wish and preview an override affecting only its member.
                app.state.requests.wish(ids["Zoe"], "Dune")
                app.state.accounts.set_caps(ids["Zoe"], Caps(bytes_per_week=GB))
                sent = []
                app.state.request_approval.send = lambda *args: sent.append(args)
                page.get_by_role("button", name="Refresh", exact=True).click()
                page.locator(".request-member").filter(has_text="Zoe").click()
                panel.get_by_role("button", name="Find releases").click()
                panel.get_by_role("radio", name="Dune.2021.2160p").check()
                expect(panel).to_contain_text("Synopsis de Dune")
                expect(warnings).to_have_count(1)
                expect(warnings).to_contain_text("Weekly quota exceeded")
                # The default folder remains reachable through the ordinary send path.
                page.get_by_label("Destination", exact=True).select_option("")
                panel.get_by_role("radio", name="Dune.2021.1080p").check()
                panel.get_by_role("button", name="Accept", exact=True).click()
                expect(page.get_by_text("No Requests here.")).to_be_visible()
                assert len(sent) == 1 and sent[0][0] == "a" * 40
                page.get_by_role("button", name="History", exact=True).click()
                expect(panel).to_contain_text("Accepted beyond the Member's weekly quota.")
                # Two pending seasons may be satisfied by one actual torrent send.
                from tests.test_series_requests import TKEY, add

                media = app.state.agent_service.media
                with media.lock, media.db:
                    for n in (1, 2):
                        add(media.db, n, f"Severance.S0{n}", "season", [n], size=2 * GB)
                    add(media.db, 3, "Severance.INTEGRALE", "complete", [1, 2], size=4 * GB)
                    media.db.execute("INSERT INTO series_title VALUES (?, '95396', 0, 0)", (TKEY,))
                    media.db.execute(
                        "INSERT INTO series_meta (tmdb, title, original_title, year,"
                        " overview, genres, status, rating, poster, fetched)"
                        " VALUES ('95396', 'Severance', 'Severance',"
                        " '2022', 'Season fixture', '[]', 'Ended', '12', '', 0)"
                    )
                    for n in (1, 2):
                        media.db.execute(
                            "INSERT INTO series_season VALUES ('95396', ?, ?, 1)", (n, f"S{n}")
                        )
                        media.db.execute(
                            "INSERT INTO series_episode VALUES ('95396', ?, 1, 'T', '')", (n,)
                        )
                media._series_changed()
                app.state.accounts.set_caps(ids["Zoe"], Caps())
                for n in (1, 2):
                    app.state.requests.ask_film(
                        ids["Zoe"], FilmAsk(f"tv-95396:{n}", f"Severance S{n}", "2022", 2 * GB)
                    )
                page.get_by_role("button", name="Refresh", exact=True).click()
                page.get_by_role("button", name="Pending", exact=True).click()
                panel.get_by_role("radio", name="Severance.INTEGRALE").check()
                expect(panel.get_by_role("button", name="S1 · Severance.INTEGRALE")).to_be_visible()
                expect(panel.get_by_role("button", name="S2 · Severance.INTEGRALE")).to_be_visible()
                expect(panel.locator(".request-impact")).to_contain_text("Member charge 4.0 Go")
                panel.get_by_role("button", name="Accept", exact=True).click()
                expect(page.get_by_text("No Requests here.")).to_be_visible()
                assert len(sent) == 2 and sent[-1][0] == f"{3:040x}"
                assert not errors
                browser.close()
        finally:
            server.should_exit = True
            worker.join(timeout=5)
