"""The subtitle providers behind `SubtitleSearch`. Public APIs only: a provider that would
need getting past bot protection is left out."""

from __future__ import annotations

import time
from typing import Any

import httpx

from torrentlinker import net
from torrentlinker.subtitle_search import (
    Candidate,
    Provider,
    ProviderError,
    QuotaExhausted,
    RateLimited,
    SubtitleSearch,
    Want,
    moviehash,
)

ORDER = ["opensubtitles"]
OPENSUBTITLES = "https://api.opensubtitles.com/api/v1"
USER_AGENT = "TorrentLinker v1"


def build(search: SubtitleSearch) -> dict[str, Provider]:
    return {"opensubtitles": OpenSubtitles(search)}


class Http:
    """One provider's HTTP calls, spaced so its per-second limit is respected."""

    def __init__(self, pause: float) -> None:
        self.pause, self._last = pause, 0.0

    def call(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        wait = self._last + self.pause - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            with net.client(timeout=20, follow_redirects=True) as http:
                return http.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            raise ProviderError(f"The provider did not answer ({type(error).__name__}).") from None
        finally:
            self._last = time.monotonic()


class OpenSubtitles(Provider):
    """OpenSubtitles.com with the Owner's own API key (and, for downloads, their account)."""

    name = "opensubtitles"
    label = "OpenSubtitles"
    KEY, USER, PASSWORD = (
        "opensubtitles-api-key",
        "opensubtitles-username",
        "opensubtitles-password",
    )

    def __init__(self, search: SubtitleSearch) -> None:
        self.search = search
        self.http = Http(pause=0.25)  # the API allows a few requests a second

    @property
    def base(self) -> str:
        return self.search.config()["urls"].get(self.name, OPENSUBTITLES).rstrip("/")

    def configured(self) -> bool:
        return bool(self.search.secret(self.KEY))

    def headers(self, token: str = "") -> dict[str, str]:
        headers = {
            "Api-Key": self.search.secret(self.KEY),
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _answer(self, response: httpx.Response) -> Any:
        if response.status_code == 429:
            raise RateLimited(
                "OpenSubtitles asks to slow down.",
                float(response.headers.get("retry-after", 10) or 10),
            )
        if response.status_code in (401, 403):
            raise ProviderError("OpenSubtitles refused the API key or the account.")
        if response.status_code == 406:
            state = self._quota(response)
            raise QuotaExhausted("OpenSubtitles daily download quota is used up.", state)
        if response.status_code >= 400:
            raise ProviderError(f"OpenSubtitles answered {response.status_code}.")
        try:
            return response.json()
        except ValueError:
            raise ProviderError("OpenSubtitles sent an unreadable answer.") from None

    def _quota(self, response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            return ""
        reset = str(body.get("reset_time_utc") or body.get("reset_time") or "")
        self.search.remember(
            self.name,
            remaining=int(body.get("remaining", 0) or 0),
            allowed=int(body.get("allowed_downloads", body.get("allowed", 0)) or 0),
            reset=reset,
        )
        return reset

    def _token(self) -> str:
        """A login token when the Owner saved their account, which downloads need; kept an hour."""
        user, password = self.search.secret(self.USER), self.search.secret(self.PASSWORD)
        if not (user and password):
            return ""
        state = self.search.state(self.name)
        if state.get("token") and state.get("token_until", 0) > self.search.clock():
            return str(state["token"])
        body = self._answer(
            self.http.call(
                "POST",
                self.base + "/login",
                headers=self.headers(),
                json={"username": user, "password": password},
            )
        )
        token = str(body.get("token") or "")
        self.search.remember(self.name, token=token, token_until=self.search.clock() + 3600)
        return token

    def find(self, want: Want, language: str) -> list[Candidate]:
        base: dict[str, str] = {"languages": language}
        attempts: list[dict[str, str]] = []
        if want.path.is_file() and (digest := moviehash(want.path)):
            attempts.append({**base, "moviehash": digest})
        if want.tmdb_id:
            if want.is_episode:
                ids = {
                    "parent_tmdb_id": want.tmdb_id,
                    "season_number": str(want.season),
                    "episode_number": str(want.episode),
                }
            else:
                ids = {"tmdb_id": want.tmdb_id}
            attempts.append({**base, **ids})
        elif want.title:
            query = {"query": want.title}
            if want.is_episode:
                query |= {"season_number": str(want.season), "episode_number": str(want.episode)}
            elif want.year:
                query["year"] = want.year
            attempts.append({**base, **query})
        found: dict[str, Candidate] = {}
        for params in attempts:  # the file hash first: its matches outrank any title match
            body = self._answer(
                self.http.call(
                    "GET",
                    self.base + "/subtitles",
                    headers=self.headers(),
                    params=dict(sorted(params.items())),
                )
            )
            for row in body.get("data") or []:
                attributes = row.get("attributes") or {}
                files = attributes.get("files") or []
                if not files or str(attributes.get("language", "")).lower()[:2] != language:
                    continue
                identifier = str(files[0].get("file_id"))
                hashed = bool(attributes.get("moviehash_match"))
                old = found.get(identifier)
                found[identifier] = Candidate(
                    self.name,
                    identifier,
                    language,
                    hash_match=hashed or bool(old and old.hash_match),
                    downloads=int(attributes.get("download_count") or 0),
                )
            if any(c.hash_match for c in found.values()):
                break
        return list(found.values())

    def fetch(self, candidate: Candidate) -> bytes:
        state = self.search.state(self.name)
        if state.get("remaining") == 0 and state.get("reset"):
            raise QuotaExhausted("OpenSubtitles daily download quota is used up.", state["reset"])
        token = self._token()
        reply = self.http.call(
            "POST",
            self.base + "/download",
            headers={**self.headers(token), "Content-Type": "application/json"},
            json={"file_id": int(candidate.identifier), "sub_format": "srt"},
        )
        body = self._answer(reply)
        self.search.remember(
            self.name,
            remaining=int(body.get("remaining", 0) or 0),
            allowed=int(body.get("allowed", body.get("requests", 0)) or 0),
            reset=str(body.get("reset_time_utc") or body.get("reset_time") or ""),
        )
        link = str(body.get("link") or "")
        if not link.startswith("http"):
            raise ProviderError("OpenSubtitles sent no download link.")
        file = self.http.call("GET", link, headers={"User-Agent": USER_AGENT})
        if file.status_code != 200:
            raise ProviderError(f"OpenSubtitles file answered {file.status_code}.")
        return file.content

    def status(self) -> dict[str, Any]:
        state = self.search.state(self.name)
        key = self.search.secret(self.KEY)
        from torrentlinker.subtitle_search import secret_hint

        return {
            "key": secret_hint(key),
            "quota_remaining": state.get("remaining"),
            "quota_allowed": state.get("allowed"),
            "quota_reset": state.get("reset", ""),
        }
