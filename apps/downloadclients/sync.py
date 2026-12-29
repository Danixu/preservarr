"""Poll qBittorrent and import completed torrents into the library."""

from __future__ import annotations

import fcntl
import logging
import os
import re
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.downloadclients.factory import client_for
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import (
    STOP_AFTER_METADATA,
    QBittorrentError,
    QBittorrentUnavailable,
)
from apps.downloadclients.qbittorrent import (
    QBittorrentClient as QBittorrentClient,
)
from apps.games.titles import normalize_loose_title

COMPLETED_STATES = {
    "uploading",
    "stalledUP",
    "pausedUP",
    "stoppedUP",
    "queuedUP",
    "forcedUP",
}
ERROR_STATES = {"error", "missingFiles"}

_PERMANENT_TORRENT_ERROR_HINTS = (
    "does not contain",
    "login failed",
    "rejected the password",
    "invalid torrent",
    "not a valid torrent",
    "unsafe",
)


def is_retryable_torrent_error(exc) -> bool:
    """Whether a client error may resolve on a later poll."""
    message = str(exc).casefold()
    return not any(
        hint in message for hint in _PERMANENT_TORRENT_ERROR_HINTS
    )


def _skip_reason(result) -> str:
    """Summarize why an import skipped its file(s), for the download queue."""
    reasons = []
    get_reason = getattr(result, "skip_reason", None)
    if callable(get_reason):
        for path in getattr(result, "skipped", None) or []:
            reason = str(get_reason(path) or "").strip()
            if reason and reason not in reasons:
                reasons.append(reason)
    return "; ".join(reasons)[:255]

logger = logging.getLogger(__name__)

_TORRENT_HASH = re.compile(r"^[a-fA-F0-9]{40}$")
_HASH_CHUNK_SIZE = 80


def _cache_key(client: DownloadClient) -> str:
    # The updated_at/client fields make the key unique even when a test (or a
    # recreated database) reuses the same primary key with different settings.
    fingerprint = (
        f"{client.pk}:{client.base_url}:{client.username}:"
        f"{client.updated_at.timestamp() if client.updated_at else 0}"
    )
    return f"downloadclients:torrents:{fingerprint}"


def _cache_seconds() -> int:
    return int(getattr(settings, "PRESERVARR_QBITTORRENT_CACHE_SECONDS", 10))


def _merge_torrents(cached: dict[str, dict], fresh: list[dict]) -> set[str]:
    returned = set()
    for torrent in fresh:
        torrent_hash = str(torrent.get("hash") or "").lower()
        if not torrent_hash:
            continue
        returned.add(torrent_hash)
        merged = dict(cached.get(torrent_hash) or {})
        merged.update(torrent)
        merged["hash"] = torrent_hash
        cached[torrent_hash] = merged
    return returned


def fetch_torrents(
    client: DownloadClient,
    items: list[DownloadItem],
    *,
    force: bool = False,
) -> list[dict]:
    """Return the client's torrents using a local cache.

    The queue only needs the torrents that are actually tracked. When every
    item has a real infohash we ask qBittorrent for those hashes only, which
    keeps the response small and fast. A full listing is reserved for old or
    manually created items that must be matched by title.
    """
    key = _cache_key(client)
    state = None if force else cache.get(key)
    hashes = []
    # A manual refresh still asks only for tracked hashes when possible; the
    # full listing is only needed for items without a real infohash.
    needs_full_list = False
    for item in items:
        value = (item.external_id or "").strip()
        if _TORRENT_HASH.match(value):
            hashes.append(value.lower())
        else:
            needs_full_list = True

    if state is not None:
        fetched_at = float(state.get("fetched_at") or 0)
        cache_is_usable = not needs_full_list or state.get("full")
        if cache_is_usable and time.time() - fetched_at < _cache_seconds():
            return list((state.get("torrents") or {}).values())

    torrent_client = client_for(client)
    try:
        if needs_full_list:
            fresh = torrent_client.torrents()
            torrents: dict[str, dict] = {}
            _merge_torrents(torrents, fresh)
            is_full = True
        else:
            torrents = dict((state or {}).get("torrents") or {})
            is_full = bool((state or {}).get("full"))
            requested = list(dict.fromkeys(hashes))
            returned: set[str] = set()
            for start in range(0, len(requested), _HASH_CHUNK_SIZE):
                chunk = requested[start : start + _HASH_CHUNK_SIZE]
                returned.update(
                    _merge_torrents(
                        torrents, torrent_client.torrents(hashes=chunk)
                    )
                )
            # A tracked hash missing from the response was removed in
            # qBittorrent (or deleted from another client).
            for torrent_hash in set(requested) - returned:
                torrents.pop(torrent_hash, None)
    except QBittorrentError:
        # A transient qBittorrent hiccup must not empty the app's queue while
        # we still have a recent snapshot.
        if state and state.get("torrents"):
            logger.warning(
                "Could not refresh qBittorrent %s; using cached torrents",
                client.name,
            )
            return list(state["torrents"].values())
        raise

    cache.set(
        key,
        {
            "torrents": torrents,
            "fetched_at": time.time(),
            "full": is_full,
        },
        timeout=max(_cache_seconds() * 10, 60),
    )
    return list(torrents.values())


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


def _join_base(base: Path, value: str) -> Path:
    """Join a torrent-relative path without duplicating its root folder."""
    path = Path(value)
    if path.is_absolute():
        return path
    parts = list(path.parts)
    if parts and parts[0].casefold() == base.name.casefold():
        parts = parts[1:]
    return base.joinpath(*parts) if parts else base


def _filesystem_index(base: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """Index the files under a shared torrent root once per sync."""
    by_name: dict[str, Path] = {}
    by_stem: dict[str, Path] = {}
    try:
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            by_name.setdefault(path.name.casefold(), path)
            by_stem.setdefault(path.stem.casefold(), path)
    except OSError:
        pass
    return by_name, by_stem


def _source_for_item(
    item: DownloadItem,
    torrent: dict | None = None,
    indexes: dict[str, tuple[dict[str, Path], dict[str, Path]]] | None = None,
) -> Path:
    """Resolve the selected file instead of scanning the torrent root.

    A shared torrent can expose its whole collection as ``content_path``. If
    we imported that directory we would walk thousands of unrelated files (and
    placeholder files qBittorrent leaves for unselected entries).
    """
    if torrent is not None:
        base = _path_for(item, torrent)
    else:
        base = Path(item.content_path) if item.content_path else Path()
    if (
        not base
        or str(base) in {"", "."}
        or base.is_file()
        or not item.target_file
    ):
        return base
    candidate = _join_base(base, item.target_file)
    if candidate.is_file():
        return candidate
    if not base.is_dir():
        return candidate

    # Older queue items stored only the basename. Locate it in the local
    # torrent root without depending on a qBittorrent request that may be
    # timing out.
    key = str(base)
    if indexes is not None and key in indexes:
        by_name, by_stem = indexes[key]
    else:
        by_name, by_stem = _filesystem_index(base)
        if indexes is not None:
            indexes[key] = (by_name, by_stem)
    target = Path(item.target_file).name.casefold()
    return (
        by_name.get(target)
        or by_stem.get(Path(target).stem)
        or candidate
    )


def import_completed(
    item: DownloadItem,
    torrent: dict | None = None,
    indexes: dict[str, tuple[dict[str, Path], dict[str, Path]]] | None = None,
):
    if item.game_id is None or item.game.platform_id is None:
        raise ValueError("The queue item has no game or platform.")
    source = _source_for_item(item, torrent, indexes)
    if not source or str(source) in {"", "."} or not source.exists():
        raise FileNotFoundError(
            f"Path {source} is not visible to Preservarr. Set the remote/local "
            "path mapping on the download client."
        )
    from apps.core.import_history import record_import_result
    from apps.library.importing import ImportFailed, import_source

    result = import_source(source, item.game)
    if not result.written and not result.skipped:
        detail = "; ".join(result.errors) or "no importable ROM files were found"
        raise ImportFailed(
            detail,
            retryable=bool(getattr(result, "retryable", False)),
        )
    record_import_result(source=source, game=item.game, result=result)
    return result


def _prepare_pending_item(item, torrent: dict, torrent_client=None) -> bool:
    """Select the target file as soon as qBittorrent has the metadata.

    Platform batches add torrents without waiting. This helper finishes the
    job on later sync passes, so a slow magnet no longer blocks the whole
    batch for up to two minutes.
    """
    if item.prepared:
        return True
    if not item.external_id or not item.target_file:
        return False
    if not _TORRENT_HASH.match(item.external_id.strip()):
        return False
    try:
        if torrent_client is None:
            torrent_client = client_for(item.client)
        if not int(torrent.get("size") or 0):
            state = torrent.get("state") or ""
            if not item.selective and state in {"pausedDL", "stoppedDL"}:
                # A torrent that predates the MetadataReceived stop condition
                # may be stopped without metadata. Start it once so
                # qBittorrent can resolve it; Preservarr-added torrents are
                # left to the stop condition.
                torrent_client.start(item.external_id)
            return False
        selected = torrent_client.select_file_now(
            item.external_id,
            item.target_file,
            disable_others=item.selective,
        )
        prepared = bool(selected)
        if selected:
            item.target_file = selected[:1024]
    except QBittorrentError as exc:
        if "does not contain" in str(exc):
            item.record_failure(exc, retryable=False)
            item.save(
                update_fields=[
                    "status",
                    "error",
                    "retry_count",
                    "next_retry_at",
                    "updated_at",
                ]
            )
        return False
    if prepared:
        item.prepared = True
        item.save(
            update_fields=["prepared", "target_file", "updated_at"]
        )
    elif selected:
        item.save(update_fields=["target_file", "updated_at"])
    return prepared


def sync_client(client: DownloadClient, *, force: bool = False) -> dict:
    """Update queued items for one qBittorrent client."""
    items = list(
        DownloadItem.objects.select_related(
            "client", "game", "game__platform"
        ).filter(client=client)
    )
    if not items:
        return {"tracked": 0, "updated": 0, "imported": 0, "failed": 0}
    # Items that own a torrent disable the unused files. Prepare them before
    # the items that reuse the same torrent, so the shared targets are raised
    # to priority 1 afterwards instead of being disabled by the owner.
    items.sort(key=lambda value: (not value.selective, value.pk))

    try:
        # Match against every tracked torrent, not only the configured
        # category: a changed category must not make existing queue items
        # look orphaned.
        torrents = fetch_torrents(client, items, force=force)
    except QBittorrentError as exc:
        return {"error": str(exc), "tracked": len(items)}

    by_hash = {
        str(torrent.get("hash") or "").lower(): torrent for torrent in torrents
    }
    updated = 0
    pending_client = None
    now = timezone.now()
    for item in items:
        if item.status == DownloadItem.Status.FAILED:
            # A missing schedule means the failure was permanent or all
            # automatic retries were used. Only manual Retry re-queues it.
            if not item.next_retry_at or item.next_retry_at > now:
                continue
            item.status = DownloadItem.Status.QUEUED
            item.error = ""
            item.next_retry_at = None
        torrent = by_hash.get((item.external_id or "").lower())
        if torrent is None and item.title:
            target = normalize_loose_title(item.title)
            for candidate in torrents:
                name = normalize_loose_title(
                    Path(str(candidate.get("name") or "")).stem
                )
                if target and name == target:
                    torrent = candidate
                    item.external_id = str(
                        candidate.get("hash") or ""
                    ).lower()[:255]
                    break
        if torrent is None:
            if (
                not item.prepared
                and item.release_url
                and _TORRENT_HASH.match((item.external_id or "").strip())
            ):
                # The batch could not add it (for example qBittorrent was
                # briefly unreachable). Retry instead of showing an error.
                if pending_client is None:
                    pending_client = client_for(client)
                try:
                    pending_client.add_torrent(
                        item.release_url,
                        category=client.category,
                        stop_condition=STOP_AFTER_METADATA,
                    )
                except QBittorrentUnavailable:
                    pass
                except QBittorrentError as exc:
                    message = str(exc).casefold()
                    if "conflict" not in message and "409" not in message:
                        item.record_failure(
                            exc,
                            retryable=is_retryable_torrent_error(exc),
                            now=now,
                        )
                        item.save(
                            update_fields=[
                                "status",
                                "error",
                                "retry_count",
                                "next_retry_at",
                                "updated_at",
                            ]
                        )
                    # A conflict means the torrent is already registered (for
                    # example, our own add was not visible in this API poll).
                    # Keep the ownership flag so the unused files are still
                    # disabled when the metadata arrives.
                else:
                    fields = ["error", "updated_at"]
                    if not item.selective:
                        item.selective = True
                        fields.append("selective")
                    if item.error:
                        item.error = ""
                    item.save(update_fields=fields)
                continue
            # A queue item without its torrent in the client is stale. Remove
            # it after a short grace period so a just-added torrent has time to
            # appear in the API.
            if now - item.added_at > timedelta(minutes=2):
                item.delete()
            continue
        if not item.prepared:
            if pending_client is None:
                pending_client = client_for(client)
            _prepare_pending_item(item, torrent, pending_client)
            if not item.prepared:
                # Metadata is still being fetched. Do not import or purge it.
                continue

        before = (
            item.status,
            item.progress,
            item.size_bytes,
            item.content_path,
            item.error,
            item.imported_at,
            item.prepared,
            item.selective,
            item.retry_count,
            item.next_retry_at,
        )
        item.content_path = str(_path_for(item, torrent))[:1024]
        item.size_bytes = int(torrent.get("size") or item.size_bytes or 0)
        state = torrent.get("state") or ""
        torrent_progress = float(torrent.get("progress") or 0)
        item.progress = min(100, max(0, round(torrent_progress * 100)))
        if state in ERROR_STATES:
            item.record_failure(
                f"qBittorrent state: {state}", now=now
            )
        elif (
            state in COMPLETED_STATES
            and torrent_progress >= 1.0
            and int(torrent.get("amount_left") or 0) == 0
        ):
            item.progress = 100
            if item.imported_at is None:
                if item.status != DownloadItem.Status.IMPORTING:
                    item.status = DownloadItem.Status.WAITING_IMPORT
                item.error = ""
            elif item.status not in {
                DownloadItem.Status.COMPLETED,
                DownloadItem.Status.SKIPPED,
            }:
                # The file was imported previously but a later poll left an
                # intermediate status behind.
                item.status = DownloadItem.Status.COMPLETED
                item.error = ""
        else:
            if item.status != DownloadItem.Status.IMPORTING:
                item.status = DownloadItem.Status.DOWNLOADING
                item.error = ""
        after = (
            item.status,
            item.progress,
            item.size_bytes,
            item.content_path,
            item.error,
            item.imported_at,
            item.prepared,
            item.selective,
            item.retry_count,
            item.next_retry_at,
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
                    "prepared",
                    "selective",
                    "retry_count",
                    "next_retry_at",
                    "updated_at",
                ]
            )
            updated += 1
    return {
        "tracked": len(items),
        "updated": updated,
        "imported": 0,
        "failed": 0,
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
                DownloadItem.Status.WAITING_IMPORT,
                DownloadItem.Status.IMPORTING,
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

    from apps.library.models import GameFile

    with_files = set(
        GameFile.objects.filter(
            game_id__in=[game.pk for game in candidates]
        ).values_list("game_id", flat=True)
    )

    changed = 0
    for game in candidates:
        if game.pk in with_files:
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


@contextmanager
def _download_import_lock():
    path = Path(settings.DATA_DIR) / "download_import.lock"
    descriptor = None
    try:
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        else:
            yield True
    finally:
        if descriptor is not None:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)


def process_waiting_imports() -> dict:
    """Import completed downloads sequentially in a separate step."""
    result = {"imported": 0, "failed": 0, "recovered": 0}
    with _download_import_lock() as acquired:
        if not acquired:
            return result
        now = timezone.now()
        # Under the single import lock, any IMPORTING row belongs to a
        # previous process that died mid-import. Put it back in the queue.
        result["recovered"] = DownloadItem.objects.filter(
            status=DownloadItem.Status.IMPORTING
        ).update(status=DownloadItem.Status.WAITING_IMPORT, updated_at=now)
        items = list(
            DownloadItem.objects.select_related(
                "client", "game", "game__platform"
            )
            .filter(status=DownloadItem.Status.WAITING_IMPORT)
            .order_by("updated_at", "pk")
        )
        filesystem_indexes: dict[
            str, tuple[dict[str, Path], dict[str, Path]]
        ] = {}
        rescan_platforms: set[int] = set()
        for item in items:
            now = timezone.now()
            claimed = DownloadItem.objects.filter(
                pk=item.pk,
                status=DownloadItem.Status.WAITING_IMPORT,
            ).update(
                status=DownloadItem.Status.IMPORTING,
                progress=100,
                error="",
                updated_at=now,
            )
            if not claimed:
                continue
            item.status = DownloadItem.Status.IMPORTING
            item.progress = 100
            item.error = ""
            try:
                imported = import_completed(
                    item, None, filesystem_indexes
                )
            except Exception as exc:  # noqa: BLE001 - record import failure
                item.record_failure(
                    exc,
                    retryable=getattr(exc, "retryable", True),
                    now=now,
                )
                result["failed"] += 1
            else:
                item.imported_at = timezone.now()
                item.error = ""
                item.retry_count = 0
                item.next_retry_at = None
                if not imported.written and imported.skipped:
                    item.status = DownloadItem.Status.SKIPPED
                    item.error = _skip_reason(imported)
                    if item.game is not None:
                        rescan_platforms.add(item.game.platform_id)
                else:
                    item.status = DownloadItem.Status.COMPLETED
                result["imported"] += 1
            item.save(
                update_fields=[
                    "status",
                    "progress",
                    "error",
                    "imported_at",
                    "retry_count",
                    "next_retry_at",
                    "updated_at",
                ]
            )
        _rescan_platforms(rescan_platforms)
    return result


def sync_all(*, force: bool = False) -> dict:
    """Poll every enabled qBittorrent client."""
    totals = {"tracked": 0, "updated": 0, "imported": 0, "failed": 0}
    errors = []
    clients = list(
        DownloadClient.objects.filter(
            enabled=True,
            implementation=DownloadClient.Implementation.QBITTORRENT,
        ).order_by("priority", "name")
    )
    for client in clients:
        result = sync_client(client, force=force)
        if result.get("error"):
            errors.append(f"{client.name}: {result['error']}")
            continue
        for key in totals:
            totals[key] += result.get(key, 0)
    import_result = process_waiting_imports()
    totals["imported"] += import_result.get("imported", 0)
    totals["failed"] += import_result.get("failed", 0)
    reconciled = reconcile_game_statuses()
    if (
        any(totals.get(key) for key in ("updated", "imported", "failed"))
        or import_result.get("recovered")
        or reconciled
    ):
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_catalogue_cache()
    totals["errors"] = errors
    return totals


__all__ = [
    "fetch_torrents",
    "import_completed",
    "is_retryable_torrent_error",
    "process_waiting_imports",
    "sync_all",
    "sync_client",
]
