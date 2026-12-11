"""The follows' limits on Usenet sends (#290). An NZB fills the disk as a torrent does, so a send
to SABnzbd or NZBGet answers to the same grant: the daily byte and count limits, shared with the
torrents the same grant sent today, and the disk reserve, checked on the client's completed
folder as this machine sees it (Path Mappings). Only the seeding rules stay torrent-only."""

from __future__ import annotations

import math
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from torrentlinker.agent.access import Access, Grant
from torrentlinker.paths import PathMapper

LEDGER = (
    "CREATE TABLE IF NOT EXISTS usenet_sends ("
    "id INTEGER PRIMARY KEY, grant_id TEXT, day TEXT, bytes INTEGER, disk TEXT)"
)


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def used_today(access: Access, actor: str) -> tuple[int, int]:
    """Bytes and count this grant sent to Usenet clients today."""
    with access.lock, access.db:
        access.db.execute(LEDGER)
        row = access.db.execute(
            "SELECT COALESCE(SUM(bytes),0), COUNT(*) FROM usenet_sends WHERE grant_id=? AND day=?",
            (actor, today()),
        ).fetchone()
    return int(row[0]), int(row[1])


def completed_folder(clients: Any, client_id: str) -> Path | None:
    """The client's completed folder on this machine: its own setting through the Path
    Mappings, or the nearest parent of it that exists here. None when it is not on this machine."""
    entry = clients.find(client_id)
    try:
        folders = clients._api(entry).folder_settings()
    except Exception:  # noqa: BLE001 - a client that does not answer cannot be measured
        return None
    mapper = PathMapper(entry.path_mappings)
    for folder in folders:
        if folder.kind == "completed":
            path = Path(mapper.to_local(folder.path))
            near = (c for c in (path, *path.parents) if c != Path(c.anchor))  # never "/"
            return next((c for c in near if c.exists()), None)
    return None


def pending_bytes(clients: Any, client_id: str) -> int:
    """What the client still has to download: it will take that much of the disk too."""
    try:
        jobs = clients._api(clients.find(client_id)).jobs()
    except Exception:  # noqa: BLE001 - unknown: counted as nothing, the free space is the guard
        return 0
    return sum(
        math.ceil(j.size * (1 - min(1.0, max(0.0, j.progress))))
        for j in jobs
        if j.state not in ("completed", "failed") and j.size > 0
    )


def check(access: Access, actor: str, grant: Grant, clients: Any, client_id: str, size: int) -> str:
    """Raise a ValueError when this release breaks the grant's daily limits or its disk reserve.
    Returns the disk the release will land on ("" when it is not on this machine)."""
    if size <= 0:
        raise ValueError("Search again: this release needs a known, positive size.")
    from torrentlinker.agent.budgets import check_space
    from torrentlinker.plan import disk_of

    with access.lock, access.db:
        torrent_bytes, torrent_count = access.db.execute(
            "SELECT COALESCE(SUM(bytes),0),COALESCE(SUM(torrents),0) FROM reservations "
            "WHERE grant_id=? AND day=?",
            (actor, today()),
        ).fetchone()
    nzb_bytes, nzb_count = used_today(access, actor)
    if (
        torrent_bytes + nzb_bytes + size > grant.daily_bytes
        or torrent_count + nzb_count + 1 > grant.daily_torrents
    ):
        raise ValueError("This operation exceeds the connection's daily download budget.")
    folder = completed_folder(clients, client_id)
    if folder is None:
        return ""
    check_space(
        shutil.disk_usage(folder).free, pending_bytes(clients, client_id), size, grant.reserve_bytes
    )
    return str(disk_of(folder))


def record(access: Access, actor: str, size: int, disk: str) -> None:
    with access.lock, access.db:
        access.db.execute(LEDGER)
        access.db.execute(
            "INSERT INTO usenet_sends (grant_id, day, bytes, disk) VALUES (?,?,?,?)",
            (actor, today(), size, disk),
        )
