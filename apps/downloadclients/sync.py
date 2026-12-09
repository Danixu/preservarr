"""Poll qBittorrent and import completed torrents into the library."""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

from django.utils import timezone

from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import QBittorrentClient, QBittorrentError
from apps.library.services import normalize_title

COMPLETED_STATES = {
    "uploading",
    "stalledUP",
    "pausedUP",
    "stoppedUP",
    "queuedUP",
    "checkingUP",
    "forcedUP",
}
ERROR_STATES = {"error", "missingFiles"}

logger = logging.getLogger(__name__)


def _rescan_platforms(platform_ids: set[int]) -> None:
    """Index files that already existed when their import was attempted.

    An import that ends up skipping every file does not write anything, so it
    normally does not trigger a library scan. If a previous import was
    interrupted after writing the file but before scanning it, the ROM exists
    on disk but stays unlinked from its game. Rescanning once per platform
    repairs that state.
    """
    if not platform_ids:
        return
    from apps.library.services import ensure_platform_root, scan_root
    from apps.platforms.models import Platform

    for platform in Platform.objects.filter(pk__in=platform_ids):
        try:
            scan_root(
                ensure_platform_root(platform),
                compute_hashes=True,
                fetch_covers=False,
            )
        except Exception:  # a scan must not break the sync
            logger.exception("Could not rescan platform %s", platform.pk)


def _map_path(client, value: str) -> Path:
    remote = (client.remote_path or "").rstrip("/")
    local = (client.local_path or "").rstrip("/")
    if remote and local and (value == remote or value.startswith(f"{remote}/")):
        value = f"{local}{value[len(remote):]}"
    return Path(value)


def _path_for(item: DownloadItem, torrent: dict) -> Path:
    value = torrent.get("content_path") or ""
    if not value:
        save_path = torrent.get("save_path") or ""
        name = torrent.get("name") or ""
        value = str(Path(save_path) / name) if save_path and name else ""
    return _map_path(item.client, value) if value else Path()


def import_completed(item: DownloadItem, torrent: dict):
    if item.game_id is None or item.game.platform_id is None:
        raise ValueError("The queue item has no game or platform.")
    source = _path_for(item, torrent)
    if not source.exists():
        raise FileNotFoundError(
            f"Path {source} is not visible to Preservarr. Set the remote/local "
            "path mapping on the download client."
        )
    from apps.library.importing import import_source

    result = import_source(source, item.game)
    if not result.written and not result.skipped:
        detail = "; ".join(result.errors) or "no importable ROM files were found"
        raise ValueError(detail)
    return result


def sync_client(client: DownloadClient) -> dict:
    """Update queued items for one qBittorrent client."""
    items = list(
        DownloadItem.objects.select_related(
            "client", "game", "game__platform"
        ).filter(client=client)
    )
    if not items:
        return {"tracked": 0, "updated": 0, "imported": 0, "failed": 0}

    try:
        # Match against every torrent, not only the configured category: a
        # changed category must not make existing queue items look orphaned.
        torrents = QBittorrentClient(client).torrents()
    except QBittorrentError as exc:
        return {"error": str(exc), "tracked": len(items)}

    by_hash = {
        str(torrent.get("hash") or "").lower(): torrent for torrent in torrents
    }
    updated = imported = failed = 0
    rescan_platforms: set[int] = set()
    now = timezone.now()
    for item in items:
        if not item.prepared:
            # The preparation job still has to add/reuse the torrent and
            # select the target file. Do not import or purge it yet.
            continue
        torrent = by_hash.get((item.external_id or "").lower())
        if torrent is None and item.title:
            target = normalize_title(item.title)
            for candidate in torrents:
                name = normalize_title(
                    Path(str(candidate.get("name") or "")).stem
                )
                if target and name == target:
                    torrent = candidate
                    item.external_id = str(
                        candidate.get("hash") or ""
                    ).lower()[:255]
                    break
        if torrent is None:
            # A queue item without its torrent in the client is stale. Remove
            # it after a short grace period so a just-added torrent has time to
            # appear in the API.
            if now - item.added_at > timedelta(minutes=2):
                item.delete()
            continue

        before = (
            item.status,
            item.progress,
            item.size_bytes,
            item.content_path,
            item.error,
            item.imported_at,
        )
        item.content_path = str(_path_for(item, torrent))[:1024]
        item.size_bytes = int(torrent.get("size") or item.size_bytes or 0)
        state = torrent.get("state") or ""
        item.progress = min(
            100, max(0, round(float(torrent.get("progress") or 0) * 100))
        )
        if state in ERROR_STATES:
            item.status = DownloadItem.Status.FAILED
            item.error = f"qBittorrent state: {state}"
        elif state in COMPLETED_STATES:
            item.progress = 100
            if item.imported_at is None:
                try:
                    result = import_completed(item, torrent)
                except Exception as exc:  # noqa: BLE001 - record import failure
                    item.status = DownloadItem.Status.FAILED
                    item.error = str(exc)[:255]
                    failed += 1
                else:
                    item.imported_at = now
                    item.error = ""
                    if not result.written and result.skipped:
                        item.status = DownloadItem.Status.SKIPPED
                        if item.game is not None:
                            rescan_platforms.add(item.game.platform_id)
                    else:
                        item.status = DownloadItem.Status.COMPLETED
                    imported += 1
            elif item.status not in {
                DownloadItem.Status.COMPLETED,
                DownloadItem.Status.SKIPPED,
            }:
                # The file was imported previously but a later poll left an
                # intermediate status behind.
                item.status = DownloadItem.Status.COMPLETED
                item.error = ""
        else:
            item.status = DownloadItem.Status.DOWNLOADING
            item.error = ""
        after = (
            item.status,
            item.progress,
            item.size_bytes,
            item.content_path,
            item.error,
            item.imported_at,
        )
        if after != before:
            item.save(
                update_fields=[
                    "status",
                    "progress",
                    "size_bytes",
                    "content_path",
                    "error",
                    "imported_at",
                    "updated_at",
                ]
            )
            updated += 1
    _rescan_platforms(rescan_platforms)
    return {
        "tracked": len(items),
        "updated": updated,
        "imported": imported,
        "failed": failed,
    }


def reconcile_game_statuses(game_ids=None) -> int:
    """Reset Downloading games that no longer have real active downloads."""
    from apps.core.models import BackgroundJob
    from apps.games.models import Game

    games = Game.objects.filter(status=Game.Status.DOWNLOADING)
    if game_ids is not None:
        games = games.filter(pk__in=list(game_ids))
    candidates = list(games)
    if not candidates:
        return 0

    active_items = set(
        DownloadItem.objects.filter(
            status__in=[
                DownloadItem.Status.QUEUED,
                DownloadItem.Status.DOWNLOADING,
            ]
        ).values_list("game_id", flat=True)
    )
    active_jobs = set()
    for data in BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.DOWNLOAD,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
    ).values_list("data", flat=True):
        game_id = (data or {}).get("game_id")
        if game_id:
            active_jobs.add(game_id)

    changed = 0
    for game in candidates:
        if game.files.exists():
            Game.objects.filter(pk=game.pk).update(
                status=Game.Status.OWNED
            )
            changed += 1
        elif game.pk not in active_items and game.pk not in active_jobs:
            Game.objects.filter(pk=game.pk).update(
                status=Game.Status.MISSING
            )
            changed += 1
    return changed


def sync_all() -> dict:
    """Poll every enabled qBittorrent client."""
    totals = {"tracked": 0, "updated": 0, "imported": 0, "failed": 0}
    errors = []
    clients = DownloadClient.objects.filter(
        enabled=True,
        implementation=DownloadClient.Implementation.QBITTORRENT,
    ).order_by("priority", "name")
    for client in clients:
        result = sync_client(client)
        if result.get("error"):
            errors.append(f"{client.name}: {result['error']}")
            continue
        for key in totals:
            totals[key] += result.get(key, 0)
    reconcile_game_statuses()
    totals["errors"] = errors
    return totals


__all__ = ["import_completed", "sync_all", "sync_client"]
