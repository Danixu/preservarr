"""Minimal qBittorrent Web API client used by the download client settings."""

from __future__ import annotations

import json
import re
import time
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

    def add_torrent(
        self, torrent_url: str, category: str = "", paused: bool = False
    ) -> None:
        self.login()
        data = {"urls": torrent_url}
        if category:
            data["category"] = category
        if paused:
            data["paused"] = "true"
            data["stopped"] = "true"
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

    def torrent_info(self, torrent_hash: str) -> list[dict]:
        self.login()
        query = urlencode({"hashes": torrent_hash})
        body = self._request(f"/api/v2/torrents/info?{query}")
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError as exc:
            raise QBittorrentError("Invalid response from qBittorrent.") from exc
        return data if isinstance(data, list) else []

    def delete_torrent(
        self, torrent_hash: str, delete_files: bool = True
    ) -> None:
        self.login()
        self._request(
            "/api/v2/torrents/delete",
            data={
                "hashes": torrent_hash,
                "deleteFiles": "true" if delete_files else "false",
            },
        )

    def torrent_files(self, torrent_hash: str) -> list[dict]:
        self.login()
        query = urlencode({"hash": torrent_hash})
        body = self._request(f"/api/v2/torrents/files?{query}")
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError as exc:
            raise QBittorrentError("Invalid response from qBittorrent.") from exc
        return data if isinstance(data, list) else []

    def set_file_priorities(
        self, torrent_hash: str, indices: list[int], priority: int
    ) -> None:
        if not indices:
            return
        self.login()
        self._request(
            "/api/v2/torrents/filePrio",
            data={
                "hash": torrent_hash,
                "id": "|".join(str(index) for index in indices),
                "priority": str(priority),
            },
        )

    def start(self, torrent_hash: str) -> None:
        self.login()
        try:
            self._request(
                "/api/v2/torrents/start",
                data={"hashes": torrent_hash},
            )
        except QBittorrentError as exc:
            # qBittorrent <= 4.x used /resume instead of /start.
            try:
                self._request(
                    "/api/v2/torrents/resume",
                    data={"hashes": torrent_hash},
                )
            except QBittorrentError:
                raise exc

    def stop(self, torrent_hash: str) -> None:
        self.login()
        try:
            self._request(
                "/api/v2/torrents/stop",
                data={"hashes": torrent_hash},
            )
        except QBittorrentError as exc:
            try:
                self._request(
                    "/api/v2/torrents/pause",
                    data={"hashes": torrent_hash},
                )
            except QBittorrentError:
                raise exc

    @staticmethod
    def _hash_from_url(url: str) -> str:
        match = re.search(r"btih:([a-zA-Z0-9]+)", url)
        return match.group(1).lower() if match else ""

    def select_file(
        self,
        torrent_hash: str,
        filename: str,
        *,
        timeout: float = 60.0,
        interval: float = 2.0,
    ) -> None:
        """Enable another file inside an existing torrent."""
        target = filename.casefold()
        deadline = time.monotonic() + timeout
        files: list[dict] = []
        while time.monotonic() < deadline:
            files = self.torrent_files(torrent_hash)
            if files:
                break
            time.sleep(interval)
        if not files:
            raise QBittorrentError(
                "qBittorrent did not return the torrent files in time."
            )

        selected = None
        for item in files:
            name = str(item.get("name") or "")
            if name.casefold().rsplit("/", 1)[-1] == target:
                selected = int(item.get("index", -1))
                break
        if selected is None or selected < 0:
            raise QBittorrentError(
                f"The torrent does not contain {filename}."
            )
        # Keep other files as they are: this torrent may already be serving
        # other queue items.
        self.set_file_priorities(torrent_hash, [selected], 1)
        self.start(torrent_hash)

    def add_torrent_selective(
        self,
        torrent_url: str,
        filename: str,
        category: str = "",
        *,
        timeout: float = 120.0,
        interval: float = 2.0,
    ) -> None:
        """Add a torrent, wait for metadata and enable only one file."""
        torrent_hash = self._hash_from_url(torrent_url)
        if not torrent_hash:
            # Without a hash we cannot select files: add it normally.
            self.add_torrent(torrent_url, category=category)
            return

        # The torrent may already be in qBittorrent. Adding it again can fail
        # with a conflict and must not reset its file priorities.
        if self.torrent_info(torrent_hash):
            self.select_file(torrent_hash, filename)
            return

        # qBittorrent needs the torrent running to fetch metadata and expose
        # the file list. We stop it again before applying file priorities.
        self.add_torrent(torrent_url, category=category)
        target = filename.casefold()
        deadline = time.monotonic() + timeout
        files: list[dict] = []
        while time.monotonic() < deadline:
            files = self.torrent_files(torrent_hash)
            if files:
                break
            time.sleep(interval)
        if not files:
            raise QBittorrentError(
                "qBittorrent did not return the torrent files in time."
            )

        selected = None
        for item in files:
            name = str(item.get("name") or "")
            if name.casefold().rsplit("/", 1)[-1] == target:
                selected = int(item.get("index", -1))
                break
        if selected is None or selected < 0:
            raise QBittorrentError(
                f"The torrent does not contain {filename}."
            )

        self.stop(torrent_hash)
        all_indices = [
            int(item.get("index", -1))
            for item in files
            if int(item.get("index", -1)) >= 0
        ]
        others = [index for index in all_indices if index != selected]
        self.set_file_priorities(torrent_hash, others, 0)
        self.set_file_priorities(torrent_hash, [selected], 1)
        self.start(torrent_hash)


def test_connection(client) -> str:
    return QBittorrentClient(client).test_connection()


__all__ = ["QBittorrentClient", "QBittorrentError", "test_connection"]
