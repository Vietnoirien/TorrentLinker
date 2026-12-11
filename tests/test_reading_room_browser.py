"""Read and listen through the Owner's real web library without a Torrent Client."""

import os
import wave
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from mutagen.id3 import TALB, TIT2, TPE1, TRCK
from mutagen.wave import WAVE
from PIL import Image

from tests.shell_support import shell_navigate
from tests.test_app_shell_browser import sign_in
from tests.test_ebooks import make_epub
from tests.test_media_api import login, scan
from tests.test_toast_errors_browser import serve
from torrentlinker.config import Settings
from torrentlinker.domain import ContentKind, LibraryFolder

pytestmark = pytest.mark.skipif(os.getenv("TL_WEB_BROWSER") != "1", reason="opt-in browser test")


@pytest.fixture
def library(tmp_path):
    books = tmp_path / "Books"
    audio = tmp_path / "Audiobooks"
    config = tmp_path / "config"
    for folder in (books, audio, config):
        folder.mkdir()
    make_epub(books / "Stories.epub")
    png = BytesIO()
    Image.new("RGB", (20, 32)).save(png, "PNG")
    with ZipFile(books / "Album.cbz", "w") as archive:
        archive.writestr("page.png", png.getvalue())
    for number, name in enumerate(("Départ", "Retour"), 1):
        path = audio / f"{number}.wav"
        with wave.open(str(path), "wb") as track:
            track.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            track.writeframes(bytes(8000 * 2 * 90))
        tagged = WAVE(path)
        tagged.add_tags()
        for frame in (
            TPE1(text="Camille"),
            TALB(text="Voyage"),
            TIT2(text=name),
            TRCK(text=str(number)),
        ):
            tagged.tags.add(frame)
        tagged.save()
    Settings(
        library_folders=[
            LibraryFolder(books, kind=ContentKind.EBOOK),
            LibraryFolder(audio, kind=ContentKind.AUDIOBOOK),
        ]
    ).save(config / "settings.json")
    server, thread, base = serve(tmp_path, roots=(books, audio))
    try:
        yield base
    finally:
        server.should_exit = True
        thread.join(5)


def test_open_read_and_resume_a_book_and_view_a_comic(library):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(locale="en-US")
        sign_in(page, library)
        shell_navigate(page, "reading")
        room = page.locator("#view-reading")
        room.get_by_role("button", name="Stories").click()
        expect(room.get_by_role("heading", name="A quiet library")).to_be_visible()
        expect(room.locator(".reading-page")).to_contain_text("A room full of stories.")
        expect(room.get_by_role("button", name="Previous")).to_be_disabled()
        room.get_by_role("button", name="Next").click()
        expect(room.locator(".reading-page")).to_contain_text("Chapter 2")
        expect(room.get_by_role("button", name="Next")).to_be_disabled()
        page.reload()
        room.get_by_role("button", name="Stories").click()
        expect(room.locator(".reading-page")).to_contain_text("Chapter 2")
        room.get_by_role("button", name="Comics", exact=True).click()
        room.get_by_role("button", name="Album").click()
        image = room.get_by_role("img", name="Page 1")
        expect(image).to_be_visible()
        assert image.evaluate("el => el.decode().then(() => el.naturalWidth)") == 20
        browser.close()


def test_audiobook_playback_and_resume_after_reloading(library):
    from playwright.sync_api import expect, sync_playwright

    with httpx.Client(base_url=library) as api, sync_playwright() as playwright:
        login(api)
        scan(api)
        query = {"kind": "audiobook", "client_id": "default"}
        chapters = api.get("/api/media", params=query).json()["rows"]
        assert {chapter["title"] for chapter in chapters} == {"Départ", "Retour"}
        assert len({chapter["book_id"] for chapter in chapters}) == 1
        browser = playwright.chromium.launch()
        page = browser.new_page(locale="fr-FR")
        sign_in(page, library)
        shell_navigate(page, "reading")
        room = page.locator("#view-reading")
        room.get_by_role("button", name="Livres audio", exact=True).click()
        book = room.get_by_role("article").filter(has_text="Voyage")
        expect(book).to_have_count(1)
        expect(book).to_contain_text("Camille · 2 chapitres")
        book.get_by_role("button", name="Écouter").click()
        player = room.locator("audio")
        expect(player).to_be_visible()
        player.evaluate("audio => audio.play()")
        with page.expect_response(
            lambda r: (
                "/api/media/sessions/" in r.url
                and r.request.post_data_json.get("report", {}).get("position", 0) >= 12
            )
        ):
            player.evaluate("audio => {audio.currentTime = 12; audio.pause()}")
        room.get_by_role("combobox", name="Chapitre").select_option(label="2. Retour")
        expect(player).to_have_attribute("aria-label", "Retour")
        player.evaluate("audio => audio.play()")
        with page.expect_response(
            lambda r: (
                "/api/media/sessions/" in r.url
                and r.request.post_data_json.get("report", {}).get("position", 0) >= 30
            )
        ):
            player.evaluate("audio => {audio.currentTime = 31; audio.pause()}")
        resume = api.get("/api/media", params={**query, "view": "continue", "resume_shelf": True})
        by_title = {chapter["title"]: chapter["position"] for chapter in resume.json()["rows"]}
        assert by_title["Départ"] >= 12 and by_title["Retour"] >= 30
        page.reload()
        room.get_by_role("button", name="Livres audio", exact=True).click()
        room.get_by_role("button", name="Reprendre", exact=True).click()
        book.get_by_role("button", name="Reprendre à", exact=False).click()
        expect(room.get_by_role("combobox", name="Chapitre")).to_have_value("1")
        page.wait_for_function("document.querySelector('#view-reading audio')?.currentTime >= 30")
        player.evaluate("audio => audio.play()")
        reports = []
        page.on(
            "response", lambda r: reports.append(r) if "/api/media/sessions/" in r.url else None
        )
        shell_navigate(page, "documentation")
        final = reports[-1]
        assert final.json()["state"]["paused"] is True
        # A report already on the wire when the page closed arrives after its final keepalive.
        old = final.request.post_data_json
        report = {**old["report"], "position": 5, "paused": False}
        report["report_sequence"] -= 1
        replay = api.post(final.url, json={**old, "report": report}).json()["state"]
        assert replay["paused"] is True and replay["position"] >= 30
        browser.close()
