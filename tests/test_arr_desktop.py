"""The desktop Settings bridge saves a Sonarr/Radarr import preview as private JSON."""

from __future__ import annotations

import json
import os
import stat


def test_import_preview_is_saved_privately_from_the_desktop(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from tests.settings_support import settings_page

    dialog = settings_page(qtbot, tmp_path)
    destination = tmp_path / "preview.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), ""))
    report = {"app": "radarr", "counts": {"imported": 2, "skipped": 1}, "title": "Amélie"}
    dialog.view.bridge.requestAsync(
        998,
        "arr",
        json.dumps(
            {
                "_client": dialog.setup.settings.active_client_id,
                "action": "download-preview",
                "value": report,
            }
        ),
    )
    assert json.loads(destination.read_text(encoding="utf-8")) == report
    if os.name != "nt":
        assert stat.S_IMODE(destination.stat().st_mode) == 0o600


def test_cancelling_the_desktop_save_writes_nothing(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from tests.settings_support import settings_page

    dialog = settings_page(qtbot, tmp_path)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    dialog.view.bridge.requestAsync(
        997,
        "arr",
        json.dumps(
            {
                "_client": dialog.setup.settings.active_client_id,
                "action": "download-preview",
                "value": {"app": "sonarr"},
            }
        ),
    )
    assert list(tmp_path.glob("*.json")) == []
