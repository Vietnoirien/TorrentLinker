"""The Owner's SABnzbd and NZBGet connections (#289): add, test, remove, and read their jobs.

Credentials live in `setup.secrets` under `usenet-<id>-password` and `usenet-<id>-api-key`.
Nothing here reads a Torrent Client profile, and no Torrent Client path reads this.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from torrentlinker.domain import PathMapping
from torrentlinker.paths import PathMapper
from torrentlinker.usenet import (
    MappedUsenet,
    UsenetClientApi,
    UsenetClientSettings,
    UsenetError,
    UsenetJob,
    UsenetKind,
    connect_usenet,
)


class UsenetClientEntry(BaseModel):
    name: str = Field(default="", max_length=100)
    kind: Literal["sabnzbd", "nzbget"] = "sabnzbd"
    host: str = Field(default="", max_length=2048)
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=4096)
    api_key: str | None = Field(default=None, max_length=4096)
    category: str | None = Field(default=None, max_length=200)
    path_mappings: list[dict[str, str]] | None = None
    enabled: bool | None = None

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        value = value.strip()
        if value and "://" not in value:
            value = "http://" + value
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("Use an http:// or https:// address.")
        return value.rstrip("/")


Connector = Callable[..., UsenetClientApi]


class UsenetClients:
    def __init__(self, setup: Any, connector: Connector = connect_usenet) -> None:
        self.root = setup._root or setup
        self.connector = connector

    @property
    def settings(self):
        return self.root.settings

    def _secret(self, entry: UsenetClientSettings, name: str) -> str:
        return str(self.root.secrets.get(entry.secret_name(name)))

    def find(self, identifier: str) -> UsenetClientSettings:
        for entry in self.settings.usenet_clients:
            if entry.id == identifier:
                return entry
        raise ValueError("Unknown Usenet client.")

    def enabled(self) -> list[UsenetClientSettings]:
        return [c for c in self.settings.usenet_clients if c.enabled]

    def rows(self) -> list[dict[str, Any]]:
        with self.root.lock:
            return [
                {
                    **asdict(c),
                    "kind": c.kind.value,
                    "kind_label": c.kind.display_name,
                    "has_password": bool(self._secret(c, "password")),
                    "has_api_key": bool(self._secret(c, "api-key")),
                }
                for c in self.settings.usenet_clients
            ]

    def _api(self, entry: UsenetClientSettings) -> UsenetClientApi:
        return self.connector(
            entry.kind,
            entry.host,
            entry.username,
            self._secret(entry, "password"),
            self._secret(entry, "api-key"),
        )

    def client(self, identifier: str) -> MappedUsenet:
        """The client with its paths in this app's view."""
        with self.root.lock:
            entry = self.find(identifier)
            if not entry.enabled:
                raise ValueError("This Usenet client is disabled.")
            return MappedUsenet(self._api(entry), PathMapper(entry.path_mappings))

    def _report(self, api: UsenetClientApi, mapper: PathMapper) -> dict[str, Any]:
        version = api.check()
        folders = [
            {"name": f.name, "path": mapper.to_local(f.path), "kind": f.kind}
            for f in api.folder_settings()
        ]
        return {"ok": True, "version": version, "categories": api.categories(), "folders": folders}

    def probe(self, body: UsenetClientEntry, identifier: str = "") -> dict[str, Any]:
        """Connect with what the dialog holds, without saving: the Test button."""
        with self.root.lock:
            saved = self.find(identifier) if identifier else None
            host = body.host or (saved.host if saved else "")
            if not host:
                raise ValueError("Enter the client's address.")
            password = (
                body.password
                if body.password is not None
                else (self._secret(saved, "password") if saved else "")
            )
            api_key = (
                body.api_key
                if body.api_key is not None
                else (self._secret(saved, "api-key") if saved else "")
            )
            username = body.username or (saved.username if saved else "")
            mappings = _mappings(body.path_mappings, saved.path_mappings if saved else [])
            try:
                api = self.connector(UsenetKind(body.kind), host, username, password, api_key)
                return self._report(api, PathMapper(mappings))
            except UsenetError as error:
                raise ValueError(self.root.secrets.redact(str(error))) from None

    def test(self, identifier: str) -> dict[str, Any]:
        with self.root.lock:
            entry = self.find(identifier)
            try:
                return self._report(self._api(entry), PathMapper(entry.path_mappings))
            except UsenetError as error:
                raise ValueError(self.root.secrets.redact(str(error))) from None

    def add(self, body: UsenetClientEntry) -> dict[str, Any]:
        name = body.name.strip()
        if not name or not body.host:
            raise ValueError("Enter the client's name and address.")
        with self.root.lock:
            if name.casefold() in {c.name.casefold() for c in self.settings.usenet_clients}:
                raise ValueError("A Usenet client already has this name.")
            report = self.probe(body)
            entry = UsenetClientSettings(
                id=uuid.uuid4().hex[:8],
                name=name,
                kind=UsenetKind(body.kind),
                host=body.host,
                username=body.username,
                category=body.category or "",
                path_mappings=_mappings(body.path_mappings, []),
                enabled=body.enabled is not False,
            )
            self.root.secrets.update(
                {
                    entry.secret_name("password"): body.password or "",
                    entry.secret_name("api-key"): body.api_key or "",
                }
            )
            self.settings.usenet_clients.append(entry)
            self.root.save()
            return {**report, "id": entry.id}

    def update(self, identifier: str, body: UsenetClientEntry) -> dict[str, Any]:
        with self.root.lock:
            entry = self.find(identifier)
            name = body.name.strip() or entry.name
            if name.casefold() in {
                c.name.casefold() for c in self.settings.usenet_clients if c.id != identifier
            }:
                raise ValueError("A Usenet client already has this name.")
            entry.name = name
            entry.kind = UsenetKind(body.kind) if body.kind else entry.kind
            entry.host = body.host or entry.host
            entry.username = body.username if body.username else entry.username
            if body.category is not None:
                entry.category = body.category
            if body.path_mappings is not None:
                entry.path_mappings = _mappings(body.path_mappings, [])
            if body.enabled is not None:
                entry.enabled = body.enabled
            values = {}
            if body.password is not None:
                values[entry.secret_name("password")] = body.password
            if body.api_key is not None:
                values[entry.secret_name("api-key")] = body.api_key
            if values:
                self.root.secrets.update(values)
            self.root.save()
            return {"ok": True}

    def remove(self, identifier: str) -> None:
        with self.root.lock:
            entry = self.find(identifier)
            self.settings.usenet_clients.remove(entry)
            self.root.secrets.update(
                {entry.secret_name("password"): "", entry.secret_name("api-key"): ""}
            )
            self.root.save()

    # -- Sending and following ---------------------------------------------------------------

    def send(self, identifier: str, name: str, data: bytes, category: str = "") -> dict[str, Any]:
        """Send an NZB: the client's id for it, and the category it went under."""
        entry = self.find(identifier)
        chosen = category or entry.category
        job_id = self.client(identifier).add(name, data, chosen)
        return {"client_id": identifier, "job_id": job_id, "category": chosen}

    def progress(self, identifier: str, job_id: str) -> UsenetJob | None:
        """The job as the client reports it now, its folder as this app sees it."""
        return self.client(identifier).job(job_id)

    def completed_folder(self, identifier: str, job_id: str) -> Path | None:
        """Where the finished download is on this machine, once the client reports it
        completed; None while it is not, or when the folder is not here."""
        job = self.progress(identifier, job_id)
        if job is None or job.state != "completed" or not job.storage:
            return None
        folder = Path(job.storage)
        return folder if folder.exists() else None


def _mappings(raw: list[dict[str, str]] | None, fallback: list[PathMapping]) -> list[PathMapping]:
    if raw is None:
        return list(fallback)
    found = []
    for item in raw:
        local, remote = str(item.get("local", "")).strip(), str(item.get("qbit", "")).strip()
        if not local or not remote:
            raise ValueError("A Path Mapping needs both paths.")
        found.append(PathMapping(local, remote))
    return found
