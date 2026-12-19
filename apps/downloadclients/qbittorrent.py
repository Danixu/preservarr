"""Minimal qBittorrent Web API client used by the download client settings."""

from __future__ import annotations

import json
import re
import time
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request

from django.conf import settings

from apps.core.outbound import (
    UnsafeURLError,
    checked_opener,
    read_limited,
    validate_outbound_url,
)


class QBittorrentError(Exception):
    """qBittorrent rejected the request or could not be reached."""


class QBittorrentUnavailable(QBittorrentError):
    """qBittorrent is temporarily unreachable or overloaded.

    Callers must not mark a download as failed for this: the torrent may be
    fine and the next sync can retry it.
    """


# Ask qBittorrent to stop the torrent by itself once it knows the file list.
# Adding in stopped mode with this condition avoids downloading any payload
# before we have selected the requested file.
STOP_AFTER_METADATA = "MetadataReceived"


class QBittorrentClient:
    def __init__(self, client, opener=None):
        self.client = client
        self.opener = opener
        self._logged_in = False

    def _opener(self):
        if self.opener is not None:
            return self.opener
        self.opener = checked_opener(HTTPCookieProcessor(CookieJar()))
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
        headers = {
            "Referer": self.client.base_url,
            "Origin": self.client.base_url,
            "User-Agent": "Preservarr/1.0",
        }
        if self.client.api_key:
            headers["Authorization"] = f"Bearer {self.client.api_key}"
        url = self._url(path)
        request = Request(
            url,
            data=payload,
            method=method or ("POST" if payload else "GET"),
            headers=headers,
        )
        timeout = getattr(
            settings,
            "PRESERVARR_QBITTORRENT_TIMEOUT",
            settings.PRESERVARR_INDEXER_TIMEOUT,
        )
        max_bytes = int(
            getattr(
                settings,
                "PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES",
                128 * 1024 * 1024,
            )
        )
        try:
            validate_outbound_url(url)
            with self._opener().open(request, timeout=timeout) as response:
                return read_limited(response, max_bytes)
        except UnsafeURLError as exc:
            raise QBittorrentError(str(exc)) from exc
        except HTTPError as exc:
            body = read_limited(exc, 1024 * 1024).decode(
                "utf-8", "replace"
            ).strip()
            if exc.code in {401, 403}:
                self._logged_in = False
            error = QBittorrentError(
                body or f"qBittorrent returned HTTP {exc.code}."
            )
            if exc.code >= 500:
                raise QBittorrentUnavailable(str(error)) from exc
            raise error from exc
        except (URLError, OSError) as exc:
            raise QBittorrentUnavailable(str(exc)) from exc

    def login(self) -> None:
        # API keys are stateless: every request carries its own Authorization
        # header, so there is no login round-trip or cookie session.
        if self.client.api_key:
            self._logged_in = True
            return
        # Keep the authenticated cookie jar for this client instance. A
        # torrent preparation makes several API calls (info, add, files,
        # priorities, start); logging in before each one doubled the number of
        # requests and was noticeably slow with qBittorrent's Web API.
        if self._logged_in:
            return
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
        self._logged_in = True

    def version(self) -> str:
        return self._request("/api/v2/app/version").decode(
            "utf-8", "replace"
        ).strip()

    def test_connection(self) -> str:
        self.login()
        return self.version()

    def add_torrent(
        self,
        torrent_url: str,
        category: str = "",
        paused: bool = False,
        stop_condition: str = "",
    ) -> None:
        self.login()
        data = {"urls": torrent_url}
        if category:
            data["category"] = category
        if paused:
            # ``paused`` is the pre-5.0 parameter and ``stopped`` the new one.
            data["paused"] = "true"
            data["stopped"] = "true"
        elif stop_condition:
            # A magnet must run until its metadata arrives for the stop
            # condition to fire. Force it out of the global "add torrents in
            # stopped state" preference, otherwise it would never resolve.
            data["paused"] = "false"
            data["stopped"] = "false"
        if stop_condition:
            data["stopCondition"] = stop_condition
        self._request("/api/v2/torrents/add", data=data)

    def torrents(
        self,
        category: str = "",
        hashes: list[str] | str | None = None,
    ) -> list[dict]:
        self.login()
        params = {}
        if category:
            params["category"] = category
        if hashes:
            if isinstance(hashes, str):
                hashes = [hashes]
            params["hashes"] = "|".join(
                dict.fromkeys(h for h in hashes if h)
            )
        query = f"?{urlencode(params)}" if params else ""
        body = self._request(f"/api/v2/torrents/info{query}")
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError as exc:
            raise QBittorrentError("Invalid response from qBittorrent.") from exc
        return data if isinstance(data, list) else []

    def torrent_info(self, torrent_hash: str) -> list[dict]:
        return self.torrents(hashes=[torrent_hash])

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

    @staticmethod
    def _file_index(files: list[dict], filename: str) -> int | None:
        target = filename.casefold()
        target_stem = Path(target).stem
        fallback = None
        for item in files:
            name = str(item.get("name") or "")
            basename = name.casefold().rsplit("/", 1)[-1]
            index = int(item.get("index", -1))
            if index < 0:
                continue
            if basename == target:
                return index
            # Release titles frequently say ".zip" while the torrent contains
            # the raw ROM (or a .7z). Match the stem before giving up.
            if not target_stem or Path(basename).stem != target_stem:
                continue
            extension = Path(basename).suffix.lower()
            if extension in {".nes", ".fds", ".unf", ".unif"}:
                return index
            if fallback is None:
                fallback = index
        return fallback

    @staticmethod
    def _file_name(files: list[dict], index: int) -> str:
        for item in files:
            if int(item.get("index", -1)) == index:
                return str(item.get("name") or "")
        return ""

    def _apply_selection(
        self,
        torrent_hash: str,
        files: list[dict],
        filename: str,
        *,
        disable_others: bool,
    ) -> str:
        """Give the requested file priority 1 and start the torrent.

        ``disable_others`` is only used for a torrent that Preservarr added
        itself. When the torrent already existed its other files may belong to
        the user or to another queue item, so their priorities are untouched.
        """
        selected = self._file_index(files, filename)
        if selected is None:
            raise QBittorrentError(
                f"The torrent does not contain {filename}."
            )
        if disable_others:
            all_indices = [
                int(item.get("index", -1))
                for item in files
                if int(item.get("index", -1)) >= 0
            ]
            others = [index for index in all_indices if index != selected]
            self.set_file_priorities(torrent_hash, others, 0)
        self.set_file_priorities(torrent_hash, [selected], 1)
        self.start(torrent_hash)
        return self._file_name(files, selected) or filename

    def _wait_for_files(
        self,
        torrent_hash: str,
        *,
        timeout: float,
        interval: float,
    ) -> list[dict]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            files = self.torrent_files(torrent_hash)
            if files:
                return files
            time.sleep(interval)
        raise QBittorrentError(
            "qBittorrent did not return the torrent files in time."
        )

    def select_file(
        self,
        torrent_hash: str,
        filename: str,
        *,
        timeout: float = 60.0,
        interval: float = 2.0,
        disable_others: bool = False,
        start_if_no_metadata: bool = True,
    ) -> str:
        """Enable another file inside a torrent, waiting for its metadata."""
        files = self.torrent_files(torrent_hash)
        if not files:
            if start_if_no_metadata:
                # An existing torrent may be stopped without metadata. Start
                # it once so qBittorrent can resolve the magnet.
                self.start(torrent_hash)
            files = self._wait_for_files(
                torrent_hash, timeout=timeout, interval=interval
            )
        return self._apply_selection(
            torrent_hash, files, filename, disable_others=disable_others
        )

    def select_file_now(
        self,
        torrent_hash: str,
        filename: str,
        *,
        disable_others: bool = False,
    ) -> str | None:
        """Select a file once metadata is available, without blocking.

        Returns the actual selected path inside the torrent, or ``None`` when
        qBittorrent has not fetched the file list yet (for example, while a
        magnet is still resolving metadata).
        """
        files = self.torrent_files(torrent_hash)
        if not files:
            return None
        return self._apply_selection(
            torrent_hash, files, filename, disable_others=disable_others
        )

    def ensure_torrent(
        self,
        torrent_url: str,
        torrent_hash: str,
        category: str = "",
    ) -> bool:
        """Make sure the torrent exists; return ``True`` if we added it.

        A new torrent is added with the ``MetadataReceived`` stop condition.
        qBittorrent starts it just long enough to resolve the magnet and then
        pauses it by itself as soon as the file list is known, so no payload
        is downloaded before we select the requested file. Adding it with the
        stopped flag as well would prevent the magnet from ever resolving.
        """
        if self.torrent_info(torrent_hash):
            return False
        try:
            self.add_torrent(
                torrent_url,
                category=category,
                stop_condition=STOP_AFTER_METADATA,
            )
        except QBittorrentError as exc:
            message = str(exc).casefold()
            if "conflict" in message or "409" in message:
                # It was added between our check and this request. Reuse it
                # instead of reporting a duplicate torrent as a failure.
                return False
            raise
        return True

    def prepare_torrent(
        self,
        torrent_url: str,
        filename: str,
        category: str = "",
        *,
        timeout: float = 120.0,
        interval: float = 2.0,
        wait: bool = True,
    ) -> tuple[str, bool]:
        """Add or reuse a torrent and select the requested file.

        Returns ``(selected_path, added)``. ``added`` is ``True`` when this
        call created the torrent, which means the remaining files must be
        disabled. With ``wait=False`` and no metadata yet, the selected path is
        empty and the caller must finish the preparation on a later sync.
        """
        torrent_hash = self._hash_from_url(torrent_url)
        if not torrent_hash:
            # Without a hash we cannot select files: add it normally.
            self.add_torrent(torrent_url, category=category)
            return "", True

        added = self.ensure_torrent(torrent_url, torrent_hash, category)
        if wait:
            selected = self.select_file(
                torrent_hash,
                filename,
                timeout=timeout,
                interval=interval,
                disable_others=added,
                start_if_no_metadata=not added,
            )
        else:
            selected = self.select_file_now(
                torrent_hash, filename, disable_others=added
            )
            if selected is None and not added:
                # An existing torrent may still be stopped without metadata.
                # Start it once; Preservarr-added torrents rely on the stop
                # condition instead of a manual resume.
                self.start(torrent_hash)
        return selected or "", added

    def add_torrent_selective(
        self,
        torrent_url: str,
        filename: str,
        category: str = "",
        *,
        timeout: float = 120.0,
        interval: float = 2.0,
    ) -> str:
        """Add a torrent, wait for metadata and enable only one file."""
        selected, _added = self.prepare_torrent(
            torrent_url,
            filename,
            category,
            timeout=timeout,
            interval=interval,
            wait=True,
        )
        return selected


def test_connection(client) -> str:
    return QBittorrentClient(client).test_connection()


__all__ = [
    "STOP_AFTER_METADATA",
    "QBittorrentClient",
    "QBittorrentError",
    "QBittorrentUnavailable",
    "test_connection",
]
