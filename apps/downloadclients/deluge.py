"""Deluge Web UI JSON-RPC client.

Deluge exposes its daemon through the Web UI at ``/json``. This adapter
implements the same torrent dictionary and file-selection interface used by
qBittorrent and Transmission.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

from django.conf import settings

from apps.core.outbound import (
    UnsafeURLError,
    read_limited,
    validate_outbound_url,
)
from apps.downloadclients.qbittorrent import (
    QBittorrentClient,
    QBittorrentError,
    QBittorrentUnavailable,
)

TORRENT_KEYS = [
    "name",
    "hash",
    "progress",
    "state",
    "total_size",
    "total_done",
    "download_payload_rate",
    "ratio",
    "save_path",
    "time_added",
    "eta",
]


class DelugeClient(QBittorrentClient):
    """Deluge daemon exposed through its Web UI JSON-RPC endpoint."""

    def __init__(self, client, opener=None):
        super().__init__(client, opener=opener)

    def _timeout(self) -> int:
        return int(
            getattr(
                settings,
                "PRESERVARR_QBITTORRENT_TIMEOUT",
                settings.PRESERVARR_INDEXER_TIMEOUT,
            )
        )

    def _rpc(self, method: str, params: list | None = None):
        if not self._logged_in and method != "auth.login":
            self.login()
        url = f"{self.client.base_url.rstrip('/')}/json"
        request = Request(
            url,
            data=json.dumps(
                {"method": method, "params": params or [], "id": 1}
            ).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Preservarr/1.0",
            },
        )
        try:
            validate_outbound_url(url)
            with self._opener().open(
                request, timeout=self._timeout()
            ) as response:
                body = read_limited(response)
        except UnsafeURLError as exc:
            raise QBittorrentError(str(exc)) from exc
        except HTTPError as exc:
            self._logged_in = False
            message = read_limited(exc, 1024 * 1024).decode(
                "utf-8", "replace"
            ).strip()
            error = QBittorrentError(
                message or f"Deluge returned HTTP {exc.code}."
            )
            if exc.code >= 500:
                raise QBittorrentUnavailable(str(error)) from exc
            raise error from exc
        except (URLError, OSError) as exc:
            raise QBittorrentUnavailable(str(exc)) from exc
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError as exc:
            raise QBittorrentError("Deluge did not return JSON.") from exc
        if data.get("error"):
            error = data["error"]
            if isinstance(error, dict):
                error = error.get("message") or error
            raise QBittorrentError(str(error))
        return data.get("result")

    def login(self) -> None:
        if self._logged_in:
            return
        result = self._rpc(
            "auth.login", [self.client.password or ""]
        )
        if result is not True:
            raise QBittorrentError("Deluge rejected the password.")
        self._logged_in = True

    def version(self) -> str:
        try:
            return str(self._rpc("daemon.get_version") or "")
        except QBittorrentError:
            return str(self._rpc("core.get_libtorrent_version") or "")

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
        options = {"add_paused": bool(paused)}
        method = (
            "core.add_torrent_magnet"
            if torrent_url.startswith("magnet:")
            else "core.add_torrent_url"
        )
        self._rpc(method, [torrent_url, options])

    @staticmethod
    def _state(state: str, progress: float) -> str:
        value = (state or "").casefold()
        if "error" in value:
            return "error"
        if "seed" in value:
            return "uploading"
        if "download" in value:
            return "downloading"
        if "pause" in value:
            return "pausedUP" if progress >= 100 else "pausedDL"
        if "queue" in value:
            return "queuedDL"
        if "check" in value:
            return "checkingDL"
        return "downloading"

    def torrents(
        self,
        category: str = "",
        hashes: list[str] | str | None = None,
    ) -> list[dict]:
        self.login()
        result = self._rpc(
            "web.update_ui", [TORRENT_KEYS, {}]
        ) or {}
        torrents = result.get("torrents") if isinstance(result, dict) else {}
        if isinstance(hashes, str):
            hashes = [hashes]
        wanted = {value.lower() for value in (hashes or []) if value}
        rows = []
        for torrent_hash, data in (torrents or {}).items():
            if not isinstance(data, dict):
                continue
            torrent_hash = str(torrent_hash).lower()
            if wanted and torrent_hash not in wanted:
                continue
            name = str(data.get("name") or "")
            save_path = str(data.get("save_path") or "")
            progress = float(data.get("progress") or 0)
            total = int(data.get("total_size") or 0)
            done = int(data.get("total_done") or 0)
            rows.append(
                {
                    "hash": torrent_hash,
                    "name": name,
                    "size": total,
                    "progress": max(0.0, min(1.0, progress / 100)),
                    "state": self._state(
                        str(data.get("state") or ""), progress
                    ),
                    "content_path": str(Path(save_path) / name)
                    if save_path and name
                    else "",
                    "save_path": save_path,
                    "amount_left": max(0, total - done),
                    "completion_on": data.get("time_added") or 0,
                    "added_on": data.get("time_added") or 0,
                    "download_payload_rate": data.get(
                        "download_payload_rate"
                    )
                    or 0,
                    "ratio": data.get("ratio") or 0,
                    "category": "",
                }
            )
        return rows

    def torrent_info(self, torrent_hash: str) -> list[dict]:
        return self.torrents(hashes=[torrent_hash])

    def delete_torrent(
        self, torrent_hash: str, delete_files: bool = True
    ) -> None:
        self.login()
        self._rpc(
            "core.remove_torrent",
            [torrent_hash, bool(delete_files)],
        )

    def torrent_files(self, torrent_hash: str) -> list[dict]:
        self.login()
        data = self._rpc(
            "web.get_torrent_files", [torrent_hash]
        ) or {}
        files = []
        for index, info in data.items():
            if isinstance(info, (list, tuple)):
                name = str(info[0]) if info else ""
                size = int(info[1]) if len(info) > 1 else 0
                priority = int(info[4]) if len(info) > 4 else 1
            elif isinstance(info, dict):
                name = str(info.get("path") or info.get("name") or "")
                size = int(info.get("size") or 0)
                priority = int(info.get("priority") or 1)
            else:
                continue
            files.append(
                {
                    "index": int(index),
                    "name": name,
                    "size": size,
                    "progress": 0,
                    "priority": priority,
                }
            )
        return sorted(files, key=lambda item: item["index"])

    def set_file_priorities(
        self, torrent_hash: str, indices: list[int], priority: int
    ) -> None:
        if not indices:
            return
        files = self.torrent_files(torrent_hash)
        priorities = [int(item.get("priority", 1)) for item in files]
        for index in indices:
            if 0 <= index < len(priorities):
                priorities[index] = priority
        self._rpc(
            "core.set_torrent_file_priorities",
            [torrent_hash, priorities],
        )

    def start(self, torrent_hash: str) -> None:
        self.login()
        self._rpc("core.resume_torrent", [torrent_hash])

    def stop(self, torrent_hash: str) -> None:
        self.login()
        self._rpc("core.pause_torrent", [torrent_hash])


def test_connection(client) -> str:
    return DelugeClient(client).test_connection()


__all__ = ["DelugeClient", "test_connection"]
