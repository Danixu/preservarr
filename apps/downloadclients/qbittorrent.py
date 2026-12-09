"""Minimal qBittorrent Web API client used by the download client settings."""

from __future__ import annotations

import json
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from django.conf import settings


class QBittorrentError(Exception):
    """qBittorrent rejected the request or could not be reached."""


class QBittorrentClient:
    def __init__(self, client, opener=None):
        self.client = client
        self.opener = opener

    def _opener(self):
        if self.opener is not None:
            return self.opener
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        return self.opener

    def _url(self, path: str) -> str:
        return f"{self.client.base_url.rstrip('/')}{path}"

    def _request(
        self,
        path: str,
        *,
        data: dict | None = None,
        method: str | None = None,
    ) -> bytes:
        payload = urlencode(data).encode() if data is not None else None
        request = Request(
            self._url(path),
            data=payload,
            method=method or ("POST" if payload else "GET"),
            headers={
                "Referer": self.client.base_url,
                "Origin": self.client.base_url,
                "User-Agent": "Preservarr/1.0",
            },
        )
        try:
            with self._opener().open(
                request, timeout=settings.PRESERVARR_INDEXER_TIMEOUT
            ) as response:
                return response.read()
        except HTTPError as exc:
            body = exc.read().decode("utf-8", "replace").strip()
            raise QBittorrentError(
                body or f"qBittorrent returned HTTP {exc.code}."
            ) from exc
        except (URLError, OSError) as exc:
            raise QBittorrentError(str(exc)) from exc

    def login(self) -> None:
        body = self._request(
            "/api/v2/auth/login",
            data={
                "username": self.client.username,
                "password": self.client.password,
            },
        )
        message = body.decode("utf-8", "replace").strip()
        # qBittorrent <= 4.x returns "Ok."; 5.x returns HTTP 204 with an empty
        # body on success. A wrong password returns "Fails.".
        if message and message.lower() != "ok.":
            raise QBittorrentError(
                "Login failed. Check the username and password."
            )

    def version(self) -> str:
        return self._request("/api/v2/app/version").decode(
            "utf-8", "replace"
        ).strip()

    def test_connection(self) -> str:
        self.login()
        return self.version()

    def add_torrent(self, torrent_url: str, category: str = "") -> None:
        self.login()
        data = {"urls": torrent_url}
        if category:
            data["category"] = category
        self._request("/api/v2/torrents/add", data=data)

    def torrents(self, category: str = "") -> list[dict]:
        self.login()
        query = f"?category={category}" if category else ""
        body = self._request(f"/api/v2/torrents/info{query}")
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError as exc:
            raise QBittorrentError("Invalid response from qBittorrent.") from exc
        return data if isinstance(data, list) else []


def test_connection(client) -> str:
    return QBittorrentClient(client).test_connection()


__all__ = ["QBittorrentClient", "QBittorrentError", "test_connection"]
