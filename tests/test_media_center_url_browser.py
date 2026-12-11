"""#237: ?mode=center opens Médias in Media Center at load, with no click (for a shared screen)."""

import os
import socket
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(os.getenv("TL_WEB_BROWSER") != "1", reason="opt-in browser test")


def test_the_url_opens_media_center_with_or_without_a_session(tmp_path):
    import uvicorn
    from playwright.sync_api import expect, sync_playwright

    from torrentlinker.config import Settings
    from torrentlinker.domain import LibraryFolder
    from torrentlinker.web.app import create_app

    root = tmp_path / "media"
    (root / "Film").mkdir(parents=True)
    (root / "Film" / "Film.2023.mp4").write_bytes(b"not a real video")
    config = tmp_path / "config"
    config.mkdir()
    settings = Settings(language="en")
    settings.library_folders = [LibraryFolder(root)]
    settings.save(config / "settings.json")
    app = create_app(
        config, password="test-password-long", roots=(root,), monitor_verifications=False
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{listener.getsockname()[1]}/"
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.02)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            centered = "document.body.classList.contains('media-center-mode')"

            # Signed out: the login screen first, then Media Center, with nothing clicked on Médias.
            page.goto(base + "?mode=center")
            expect(page.locator("#login-screen")).to_be_visible()
            assert not page.evaluate(centered)
            page.get_by_label("Server password").fill("test-password-long")
            page.locator("#login-form button.primary").click()
            page.wait_for_function(f"() => {centered}")
            expect(page.locator("#app-sidebar")).to_be_hidden()
            expect(page.locator("#media-frame")).to_be_visible()
            assert page.url.endswith("#/media") or "#/media/" in page.url
            # The login click may grant native fullscreen. Escape leaves either layout.
            page.keyboard.press("Escape")
            page.wait_for_function(f"() => !{centered}")
            expect(page.locator("#app-sidebar")).to_be_visible()
            # The parameter chooses the starting state only: no saved preference.
            assert not page.evaluate("Object.keys(localStorage).some(k => /center/i.test(k))")

            # A fresh tab shares the session but has received no user gesture.
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.add_init_script("""
                document.addEventListener('fullscreenerror', () => {
                    console.info('Media Center fullscreen refused');
                }, {once: true});
            """)
            with page.expect_console_message(lambda m: m.text == "Media Center fullscreen refused"):
                page.goto(base + "?mode=center")
            assert page.evaluate("document.fullscreenElement === null")
            assert page.evaluate(centered)
            expect(page.locator("#app-sidebar")).to_be_hidden()

            # An unrelated native fullscreen change does not own this layout.
            page.evaluate("document.dispatchEvent(new Event('fullscreenchange'))")
            assert page.evaluate(centered)
            center = page.frame_locator("#media-frame").locator("#media-center-mode")
            expect(center).to_have_attribute("aria-label", "Return to TorrentLinker")
            expect(center).to_have_attribute("title", "Return to TorrentLinker")
            expect(center).to_have_attribute("aria-pressed", "true")
            center.click()
            expect(page.locator("#app-sidebar")).to_be_visible()

            # A direct click requests native fullscreen and restores the layout on native exit.
            center.click()
            page.wait_for_function("() => document.fullscreenElement === document.documentElement")
            expect(page.locator("#app-sidebar")).to_be_hidden()
            page.evaluate("document.exitFullscreen()")
            expect(page.locator("#app-sidebar")).to_be_visible()
            expect(center).to_have_attribute("title", "Media Center mode")
            expect(center).to_have_attribute("aria-label", "Media Center mode")
            expect(center).to_have_attribute("aria-pressed", "false")
            assert not page.evaluate(centered)

            # Leaving the media view exits the mode.
            page.reload()
            page.wait_for_function(f"() => {centered}")
            page.evaluate("navigate('torrents')")
            page.wait_for_function(f"() => !{centered}")

            # Without the parameter nothing changes.
            page.goto(base)
            expect(page.locator("#app-sidebar")).to_be_visible()
            assert not page.evaluate(centered)
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
