"""Transmission JSON-RPC client.

Transmission exposes a single RPC endpoint and uses an HTTP session-id
handshake. This adapter keeps the interface used by the rest of Preservarr
(qBittorrent-shaped torrent dictionaries and the same selection helpers).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

from django.conf import settings

from apps.core.outbound import UnsafeURLError, read_limited
from apps.core.outbound import open_url as urlopen
from apps.downloadclients.qbittorrent import (
    QBittorrentClient,
    QBittorrentError,
    QBittorrentUnavailable,
)

RPC_PATH = "/transmission/rpc"
TORRENT_FIELDS = [
    "id",
    "hashString",
    "name",
    "totalSize",
    "percentDone",
    "status",
    "error",
    "errorString",
    "downloadDir",
    "leftUntilDone",
    "isFinished",
    "doneDate",
    "addedDate",
    "rateDownload",
    "uploadRatio",
]


class TransmissionClient(QBittorrentClient):
    """A Transmission daemon exposed through its JSON-RPC endpoint."""

    def __init__(self, client, opener=None):
        super().__init__(client, opener=opener)
        self._session_id = ""

    def _timeout(self) -> int:
        return int(
            getattr(
                settings,
                "PRESERVARR_QBITTORRENT_TIMEOUT",
                settings.PRESERVARR_INDEXER_TIMEOUT,
            )
        )

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Preservarr/1.0",
        }
        if self.client.username or self.client.password:
            token = base64.b64encode(
                f"{self.client.username}:{self.client.password}".encode()
            ).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        if self._session_id:
            headers["X-Transmission-Session-Id"] = self._session_id
        return headers

    def _rpc(
        self, method: str, arguments: dict | None = None, retry: bool = True
    ) -> dict:
        payload = json.dumps(
            {"method": method, "arguments": arguments or {}}
        ).encode("utf-8")
        request = Request(
            f"{self.client.base_url.rstrip('/')}{RPC_PATH}",
            data=payload,
            method="POST",
            headers=self._headers(),
        )
        try:
            with urlopen(request, timeout=self._timeout()) as response:
                body = read_limited(response)
        except UnsafeURLError as exc:
            raise QBittorrentError(str(exc)) from exc
        except HTTPError as exc:
            if exc.code == 409 and retry:
                self._session_id = (
                    exc.headers.get("X-Transmission-Session-Id") or ""
                )
                if self._session_id:
                    return self._rpc(method, arguments, retry=False)
            if exc.code >= 500:
                raise QBittorrentUnavailable(
                    f"Transmission returned HTTP {exc.code}."
                ) from exc
            raise QBittorrentError(
                f"Transmission returned HTTP {exc.code}."
            ) from exc
        except (URLError, OSError) as exc:
            raise QBittorrentUnavailable(str(exc)) from exc
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError as exc:
            raise QBittorrentError(
                "Transmission did not return JSON."
            ) from exc
        result = str(data.get("result") or "")
        if result != "success":
            raise QBittorrentError(
                str(data.get("result") or "Transmission rejected the request.")
            )
        arguments = data.get("arguments")
        return arguments if isinstance(arguments, dict) else {}

    def login(self) -> None:
        # Basic auth is sent on every request. The session-id handshake is
        # handled lazily by _rpc.
        self._session_id = self._session_id or ""
        self._logged_in = True

    def version(self) -> str:
        return str(self._rpc("session-get").get("version") or "")

    def test_connection(self) -> str:
        return self.version()

    def add_torrent(
        self,
        torrent_url: str,
        category: str = "",
        paused: bool = False,
        stop_condition: str = "",
    ) -> None:
        # Transmission has no MetadataReceived stop condition. Add paused so
        # no payload is downloaded before the file selection; prepare_torrent
        # starts it briefly when metadata is still missing.
        self._rpc(
            "torrent-add",
            {
                "filename": torrent_url,
                "paused": bool(paused or stop_condition),
            },
        )

    @staticmethod
    def _state(torrent: dict) -> str:
        if int(torrent.get("error") or 0):
            return "error"
        progress = float(torrent.get("percentDone") or 0)
        status = int(torrent.get("status") or 0)
        if torrent.get("isFinished") or progress >= 1:
            return "uploading"
        if status == 4:
            return "downloading"
        if status == 6:
            return "uploading"
        if status == 2:
            return "checkingDL"
        if status in {3, 5}:
            return "queuedDL"
        if status == 0:
            return "pausedUP" if progress >= 1 else "pausedDL"
        return "downloading"

    def torrents(
        self,
        category: str = "",
        hashes: list[str] | str | None = None,
    ) -> list[dict]:
        arguments: dict = {"fields": TORRENT_FIELDS}
        if hashes:
            if isinstance(hashes, str):
                hashes = [hashes]
            arguments["ids"] = list(dict.fromkeys(h for h in hashes if h))
        data = self._rpc("torrent-get", arguments)
        result = []
        for torrent in data.get("torrents") or []:
            if not isinstance(torrent, dict):
                continue
            name = str(torrent.get("name") or "")
            download_dir = str(torrent.get("downloadDir") or "")
            result.append(
                {
                    "hash": str(torrent.get("hashString") or "").lower(),
                    "name": name,
                    "size": int(torrent.get("totalSize") or 0),
                    "progress": float(torrent.get("percentDone") or 0),
                    "state": self._state(torrent),
                    "content_path": str(
                        Path(download_dir) / name
                    ) if download_dir and name else "",
                    "save_path": download_dir,
                    "amount_left": int(torrent.get("leftUntilDone") or 0),
                    "completion_on": torrent.get("doneDate") or 0,
                    "added_on": torrent.get("addedDate") or 0,
                    "download_payload_rate": torrent.get("rateDownload") or 0,
                    "ratio": torrent.get("uploadRatio") or 0,
                    "category": "",
                }
            )
        return result

    def delete_torrent(
        self, torrent_hash: str, delete_files: bool = True
    ) -> None:
        self._rpc(
            "torrent-remove",
            {
                "ids": [torrent_hash],
                "delete-local-data": bool(delete_files),
            },
        )

    def torrent_files(self, torrent_hash: str) -> list[dict]:
        data = self._rpc(
            "torrent-get",
            {
                "ids": [torrent_hash],
                "fields": ["files", "fileStats"],
            },
        )
        torrents = data.get("torrents") or []
        if not torrents:
            return []
        torrent = torrents[0]
        files = torrent.get("files") or []
        stats = torrent.get("fileStats") or []
        result = []
        for index, item in enumerate(files):
            if not isinstance(item, dict):
                continue
            stat = stats[index] if index < len(stats) else {}
            size = int(item.get("length") or 0)
            completed = int(item.get("bytesCompleted") or 0)
            result.append(
                {
                    "index": index,
                    "name": str(item.get("name") or ""),
                    "size": size,
                    "progress": (completed / size) if size else 0,
                    "priority": 1 if stat.get("wanted", True) else 0,
                }
            )
        return result

    def set_file_priorities(
        self, torrent_hash: str, indices: list[int], priority: int
    ) -> None:
        if not indices:
            return
        arguments: dict = {"ids": [torrent_hash]}
        if priority > 0:
            arguments["files-wanted"] = list(indices)
            arguments["priority-high"] = list(indices)
        else:
            arguments["files-unwanted"] = list(indices)
        self._rpc("torrent-set", arguments)

    def start(self, torrent_hash: str) -> None:
        self._rpc("torrent-start", {"ids": [torrent_hash]})

    def stop(self, torrent_hash: str) -> None:
        self._rpc("torrent-stop", {"ids": [torrent_hash]})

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
        torrent_hash = self._hash_from_url(torrent_url)
        if not torrent_hash:
            self.add_torrent(torrent_url, category=category)
            return "", True

        added = self.ensure_torrent(torrent_url, torrent_hash, category)
        files = self.torrent_files(torrent_hash)
        if not files:
            # A paused magnet may not resolve its metadata on its own. Start
            # it until the file list exists, then stop it before selecting.
            self.start(torrent_hash)
            if not wait:
                return "", added
            files = self._wait_for_files(
                torrent_hash, timeout=timeout, interval=interval
            )
            self.stop(torrent_hash)
        selected = self._apply_selection(
            torrent_hash, files, filename, disable_others=added
        )
        return selected or "", added


__all__ = ["TransmissionClient"]
