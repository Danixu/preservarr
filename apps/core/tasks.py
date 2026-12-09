"""In-process background jobs for long-running web actions.

Requests only enqueue a ``BackgroundJob``.  A daemon worker drains the queue
one platform at a time and updates a progress counter that the notification
panel can display.  A file lock keeps the queue serialised even when the app
runs with several Gunicorn workers.
"""

from __future__ import annotations

import fcntl
import logging
import os
import threading
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections
from django.urls import reverse
from django.utils import timezone

from apps.core.models import BackgroundJob, Notification

logger = logging.getLogger(__name__)

STALE_JOB_HOURS = 6
_worker_lock = threading.Lock()
_worker_thread: threading.Thread | None = None
_worker_wakeup = threading.Event()


def notify(
    user,
    title: str,
    message: str = "",
    *,
    level: str = Notification.Level.INFO,
    url: str = "",
) -> Notification | None:
    """Create a notification for ``user`` if there is a recipient."""
    if user is None:
        return None
    return Notification.objects.create(
        user=user,
        level=level,
        title=title,
        message=message,
        url=url,
    )


class ProgressTracker:
    """Thread-safe progress counter that flushes to the job every second."""

    def __init__(self, job_id: int):
        self.job_id = job_id
        self._current = 0
        self._total = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._tick,
            name=f"preservarr-progress-{self.job_id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self.flush()

    def set_total(self, total: int) -> None:
        with self._lock:
            self._total = max(0, int(total))
            self._current = min(self._current, self._total)

    def advance(self, amount: int = 1) -> None:
        with self._lock:
            self._current += max(0, int(amount))
            if self._total:
                self._current = min(self._current, self._total)

    def _tick(self) -> None:
        while not self._stop.wait(1):
            self.flush()

    def flush(self) -> None:
        with self._lock:
            current = self._current
            total = self._total
        try:
            close_old_connections()
            BackgroundJob.objects.filter(pk=self.job_id).update(
                progress_current=current, progress_total=total
            )
        except Exception:  # the database may be busy or shutting down
            logger.debug("Could not flush progress for job %s", self.job_id)
        finally:
            close_old_connections()


def _cover_result_message(result: dict) -> str:
    parts = []
    if result.get("updated"):
        parts.append(
            f"{result['updated']} cover"
            f"{'' if result['updated'] == 1 else 's'} added or repaired"
        )
    if result.get("broken"):
        parts.append(
            f"{result['broken']} broken cover"
            f"{'' if result['broken'] == 1 else 's'} removed"
        )
    if result.get("failed"):
        parts.append(
            f"{result['failed']} cover"
            f"{'' if result['failed'] == 1 else 's'} could not be downloaded"
        )
    if not parts:
        return "No missing or broken covers were found."
    return ", ".join(parts) + "."


def _run_cover_update(job_id: int) -> None:
    """Run one claimed cover job and record its result."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        platform = job.platform
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The platform no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        if job.status == BackgroundJob.Status.QUEUED:
            job.started_at = timezone.now()
        job.status = BackgroundJob.Status.RUNNING
        job.message = f"Updating covers for {platform.name}…"
        job.save(update_fields=["status", "started_at", "message"])

        tracker.start()
        from apps.games.covers import update_platform_covers

        result = update_platform_covers(
            platform,
            only_missing=False,
            verify_existing=True,
            progress=tracker,
        )
        tracker.stop()

        if result.get("error") == "unsupported":
            job.status = BackgroundJob.Status.ERROR
            job.message = f"No cover source is available for {platform.name}."
            level = Notification.Level.WARNING
        elif result.get("error") == "disabled":
            job.status = BackgroundJob.Status.ERROR
            job.message = "Cover downloads are disabled in Settings."
            level = Notification.Level.WARNING
        elif result.get("error"):
            job.status = BackgroundJob.Status.ERROR
            job.message = (
                f"Could not download covers for {platform.name}: "
                f"{result['error']}"
            )
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _cover_result_message(result)
            level = Notification.Level.SUCCESS

        job.data = result
        job.progress_current = result.get("checked", 0)
        job.progress_total = result.get("checked", 0)
        job.finished_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "message",
                "data",
                "progress_current",
                "progress_total",
                "finished_at",
            ]
        )
        notify(
            job.user,
            f"Cover update finished: {platform.name}",
            job.message,
            level=level,
            url=reverse("games:platform", args=[platform.pk]),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Cover update job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Unexpected error: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Cover update failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed job %s", job_id)
    finally:
        close_old_connections()


def active_job(platform, kind) -> BackgroundJob | None:
    """Return a queued/running job of ``kind`` for a platform."""
    cutoff = timezone.now() - timedelta(hours=STALE_JOB_HOURS)
    return BackgroundJob.objects.filter(
        kind=kind,
        platform=platform,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        created_at__gte=cutoff,
    ).first()


def active_cover_job(platform) -> BackgroundJob | None:
    return active_job(platform, BackgroundJob.Kind.COVERS)


# Kept for callers and tests written before the queue existed.
running_cover_job = active_cover_job


def active_jobs():
    """All queued or running jobs, oldest first."""
    cutoff = timezone.now() - timedelta(hours=STALE_JOB_HOURS)
    return (
        BackgroundJob.objects.filter(
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
            ],
            created_at__gte=cutoff,
        )
        .select_related("platform")
        .order_by("created_at")
    )


def _expire_stale_jobs(platform, kind) -> None:
    cutoff = timezone.now() - timedelta(hours=STALE_JOB_HOURS)
    stale = BackgroundJob.objects.filter(
        kind=kind,
        platform=platform,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        created_at__lt=cutoff,
    )
    label = {
        BackgroundJob.Kind.COVERS: "Cover update",
        BackgroundJob.Kind.METADATA: "Metadata update",
        BackgroundJob.Kind.SCAN: "Library scan",
        BackgroundJob.Kind.DOWNLOAD: "Game download",
        BackgroundJob.Kind.SEARCH: "Indexer search",
        BackgroundJob.Kind.AUTO_SEARCH: "Automatic search",
    }.get(kind, "Background task")
    for job in stale:
        job.status = BackgroundJob.Status.ERROR
        job.message = "The job was interrupted or timed out."
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            f"{label} stopped: {platform.name}",
            job.message,
            level=Notification.Level.WARNING,
        )


def _lock_path() -> Path:
    return Path(settings.DATA_DIR) / "cover_queue.lock"


def _try_queue_lock():
    try:
        descriptor = os.open(_lock_path(), os.O_CREAT | os.O_RDWR, 0o644)
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def _release_queue_lock(descriptor) -> None:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def recover_orphaned_jobs() -> int:
    """Requeue jobs left RUNNING by a process that no longer holds the lock.

    Called only while the queue lock is held, so any RUNNING job belongs to a
    worker that died (for example after a server restart). Requeueing lets it
    finish instead of appearing active forever.
    """
    orphaned = BackgroundJob.objects.filter(
        status=BackgroundJob.Status.RUNNING
    )
    count = orphaned.count()
    if count:
        orphaned.update(
            status=BackgroundJob.Status.QUEUED,
            progress_current=0,
            progress_total=0,
            started_at=None,
            message="Resuming the interrupted task…",
        )
        logger.warning("Requeued %s interrupted background job(s)", count)
    return count


def _claim_next_job() -> int | None:
    cutoff = timezone.now() - timedelta(hours=STALE_JOB_HOURS)
    while True:
        job = (
            BackgroundJob.objects.filter(
                status=BackgroundJob.Status.QUEUED,
                created_at__gte=cutoff,
            )
            .order_by("created_at")
            .first()
        )
        if job is None:
            return None
        updated = BackgroundJob.objects.filter(
            pk=job.pk, status=BackgroundJob.Status.QUEUED
        ).update(
            status=BackgroundJob.Status.RUNNING,
            started_at=timezone.now(),
        )
        if updated:
            return job.pk


def _run_job(job_id: int) -> None:
    """Dispatch a claimed job to its runner."""
    kind = (
        BackgroundJob.objects.filter(pk=job_id)
        .values_list("kind", flat=True)
        .first()
    )
    if kind == BackgroundJob.Kind.METADATA:
        _run_metadata_update(job_id)
    elif kind == BackgroundJob.Kind.SCAN:
        _run_library_scan(job_id)
    elif kind == BackgroundJob.Kind.DOWNLOAD:
        _run_game_download(job_id)
    elif kind == BackgroundJob.Kind.SEARCH:
        _run_indexer_search(job_id)
    elif kind == BackgroundJob.Kind.AUTO_SEARCH:
        _run_platform_auto_search(job_id)
    else:
        _run_cover_update(job_id)


def _queue_loop() -> None:
    while True:
        descriptor = _try_queue_lock()
        if descriptor is None:
            _worker_wakeup.wait(5)
            _worker_wakeup.clear()
            continue

        job_id = None
        try:
            recover_orphaned_jobs()
            job_id = _claim_next_job()
            if job_id is not None:
                _run_job(job_id)
        except Exception:  # pragma: no cover - keep the worker alive
            logger.exception("Background queue worker failed")
        finally:
            _release_queue_lock(descriptor)

        if job_id is None:
            _worker_wakeup.wait(15)
            _worker_wakeup.clear()


def ensure_cover_worker() -> None:
    """Start the single queue worker for this process if needed."""
    global _worker_thread
    with _worker_lock:
        if _worker_thread is not None and _worker_thread.is_alive():
            return
        _worker_thread = threading.Thread(
            target=_queue_loop,
            name="preservarr-cover-queue",
            daemon=True,
        )
        _worker_thread.start()


def start_cover_update(platform, user) -> tuple[BackgroundJob, bool]:
    """Queue a cover update for the whole platform.

    Returns the job and whether it was newly queued.  A second click while
    the same platform is queued or running reuses the existing job.
    """
    _expire_stale_jobs(platform, BackgroundJob.Kind.COVERS)
    active = active_cover_job(platform)
    if active is not None:
        return active, False

    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.COVERS,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=f"Waiting to update covers for {platform.name}…",
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _metadata_result_message(result: dict) -> str:
    parts = []
    if result.get("updated"):
        parts.append(
            f"{result['updated']} game"
            f"{'' if result['updated'] == 1 else 's'} updated"
        )
    if result.get("failed"):
        parts.append(
            f"{result['failed']} could not be updated"
        )
    if not parts:
        return "Metadata is already up to date."
    return ", ".join(parts) + "."


def _run_metadata_update(job_id: int) -> None:
    """Refresh the text metadata of a whole platform."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        platform = job.platform
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The platform no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        if job.status == BackgroundJob.Status.QUEUED:
            job.started_at = timezone.now()
        job.status = BackgroundJob.Status.RUNNING
        job.message = f"Updating metadata for {platform.name}…"
        job.save(update_fields=["status", "started_at", "message"])

        tracker.start()
        from apps.games.metadata import update_platform_metadata

        result = update_platform_metadata(platform, progress=tracker)
        tracker.stop()

        error = result.get("error")
        if error == "not_configured":
            job.status = BackgroundJob.Status.ERROR
            job.message = "ScreenScraper credentials are not configured."
            level = Notification.Level.WARNING
        elif error == "unsupported":
            job.status = BackgroundJob.Status.ERROR
            job.message = (
                f"No ScreenScraper system matched {platform.name}."
            )
            level = Notification.Level.WARNING
        elif error:
            job.status = BackgroundJob.Status.ERROR
            job.message = (
                f"Could not update metadata for {platform.name}: {error}"
            )
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _metadata_result_message(result)
            level = Notification.Level.SUCCESS

        job.data = result
        job.progress_current = result.get("checked", 0)
        job.progress_total = result.get("checked", 0)
        job.finished_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "message",
                "data",
                "progress_current",
                "progress_total",
                "finished_at",
            ]
        )
        notify(
            job.user,
            f"Metadata update finished: {platform.name}",
            job.message,
            level=level,
            url=reverse("games:platform", args=[platform.pk]),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Metadata update job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Unexpected error: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Metadata update failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed job %s", job_id)
    finally:
        close_old_connections()


def start_metadata_update(platform, user) -> tuple[BackgroundJob, bool]:
    """Queue a metadata refresh for every game on a platform."""
    _expire_stale_jobs(platform, BackgroundJob.Kind.METADATA)
    active = active_job(platform, BackgroundJob.Kind.METADATA)
    if active is not None:
        return active, False

    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.METADATA,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=f"Waiting to update metadata for {platform.name}…",
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _scan_result_message(result: dict) -> str:
    parts = [
        f"{result.get('files_found', 0)} files indexed",
        f"{result.get('files_imported', 0)} new",
        f"{result.get('files_removed', 0)} removed",
    ]
    if result.get("failed"):
        parts.append(f"{result['failed']} root(s) failed")
    return ", ".join(parts) + "."


def _run_library_scan(job_id: int) -> None:
    """Scan the platform folders and remove files that disappeared."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        platform = job.platform
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The platform no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        if job.status == BackgroundJob.Status.QUEUED:
            job.started_at = timezone.now()
        job.status = BackgroundJob.Status.RUNNING
        job.message = f"Scanning library for {platform.name}…"
        job.save(update_fields=["status", "started_at", "message"])

        tracker.start()
        from apps.library.services import scan_platform

        result = scan_platform(platform, progress=tracker)
        tracker.stop()

        if result["roots"] and result["failed"] == result["roots"]:
            job.status = BackgroundJob.Status.ERROR
            job.message = (
                f"Could not scan {platform.name}. Check that its folder exists."
            )
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _scan_result_message(result)
            level = (
                Notification.Level.WARNING
                if result["failed"]
                else Notification.Level.SUCCESS
            )

        job.data = result
        job.finished_at = timezone.now()
        job.save(
            update_fields=["status", "message", "data", "finished_at"]
        )
        notify(
            job.user,
            f"Library scan finished: {platform.name}",
            job.message,
            level=level,
            url=reverse("games:platform", args=[platform.pk]),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Library scan job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Unexpected error: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Library scan failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed job %s", job_id)
    finally:
        close_old_connections()


def _run_torrent_download(job_id: int) -> None:
    """Add a torrent paused, select only the requested file and resume it."""
    close_old_connections()
    try:
        from apps.downloadclients.models import DownloadClient, DownloadItem
        from apps.downloadclients.qbittorrent import (
            QBittorrentClient,
            QBittorrentError,
        )
        from apps.games.models import Game
        from apps.indexers.services import Release

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        data = job.data or {}
        game = (
            Game.objects.select_related("platform")
            .filter(pk=data.get("game_id"))
            .first()
        )
        item = DownloadItem.objects.filter(pk=data.get("item_id")).first()
        client = DownloadClient.objects.filter(
            pk=data.get("client_id"), enabled=True
        ).first()
        if game is None or item is None or client is None:
            raise RuntimeError("The torrent job references missing data.")

        # The sync loop may have marked the item failed before this
        # preparation job had a chance to select the file. Reset it now.
        item.status = DownloadItem.Status.QUEUED
        item.error = ""
        item.save(update_fields=["status", "error", "updated_at"])

        release = Release(**data["release"])
        reuse = bool(data.get("reuse"))
        job.status = BackgroundJob.Status.RUNNING
        job.started_at = job.started_at or timezone.now()
        job.message = (
            f"Adding another file from the existing torrent for {game.title}…"
            if reuse
            else f"Preparing torrent for {game.title}…"
        )
        job.save(update_fields=["status", "started_at", "message"])

        try:
            torrent_client = QBittorrentClient(client)
            if reuse:
                torrent_client.select_file(
                    item.external_id,
                    release.filename or release.title,
                )
            else:
                torrent_client.add_torrent_selective(
                    release.url,
                    release.filename or release.title,
                    category=client.category,
                )
        except QBittorrentError as exc:
            item.status = DownloadItem.Status.FAILED
            item.error = str(exc)[:255]
            item.save(update_fields=["status", "error", "updated_at"])
            raise

        item.prepared = True
        item.save(update_fields=["prepared", "updated_at"])
        job.status = BackgroundJob.Status.SUCCESS
        job.message = (
            f"Added another file to the existing torrent for {game.title}."
            if reuse
            else (
                f"Torrent added for {game.title}; only the selected file will "
                "download."
            )
        )
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            f"Torrent queued: {game.title}",
            job.message,
            level=Notification.Level.SUCCESS,
            url=game.get_absolute_url(),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Torrent download job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Torrent preparation failed: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Torrent preparation failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed torrent %s", job_id)
    finally:
        close_old_connections()


def _run_game_download(job_id: int) -> None:
    """Download one direct release and rescan the platform folder."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        from apps.games.models import Game
        from apps.indexers.downloads import download_release
        from apps.indexers.services import Release
        from apps.library.importing import import_source

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        data = job.data or {}
        if data.get("mode") == "torrent":
            _run_torrent_download(job_id)
            return
        game = (
            Game.objects.select_related("platform")
            .filter(pk=data.get("game_id"))
            .first()
        )
        if game is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The game no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        release = Release(**data["release"])
        if job.status == BackgroundJob.Status.QUEUED:
            job.started_at = timezone.now()
        job.status = BackgroundJob.Status.RUNNING
        job.message = f"Downloading {release.title}…"
        job.save(update_fields=["status", "started_at", "message"])

        tracker.start()
        if release.size:
            tracker.set_total(release.size)
        path = download_release(game, release, progress=tracker)
        tracker.stop()

        result = import_source(path, game)
        if not result.written and not result.skipped:
            detail = "; ".join(result.errors) or "no importable ROM files found"
            raise RuntimeError(detail)
        if not result.errors:
            path.unlink(missing_ok=True)

        imported_names = ", ".join(
            p.name for p in (result.written or result.skipped)[:5]
        )
        job.status = BackgroundJob.Status.SUCCESS
        job.message = (
            f"Downloaded and imported {imported_names} into "
            f"{game.platform.name}."
        )
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            f"Download finished: {game.title}",
            job.message,
            level=Notification.Level.SUCCESS,
            url=game.get_absolute_url(),
        )
    except Exception as exc:
        logger.exception("Download job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            game = None
            if job.data.get("game_id"):
                from apps.games.models import Game

                game = Game.objects.filter(pk=job.data["game_id"]).first()
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Download failed: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            if game is not None and not game.files.exists():
                game.status = Game.Status.MISSING
                game.save(update_fields=["status"])
            notify(
                job.user,
                "Game download failed",
                job.message,
                level=Notification.Level.ERROR,
                url=game.get_absolute_url() if game else "",
            )
        except Exception:
            logger.exception("Could not record failed download %s", job_id)
    finally:
        close_old_connections()


def start_game_download(game, release, user) -> tuple[BackgroundJob, bool]:
    """Queue a direct download for a single game."""
    _expire_stale_jobs(game.platform, BackgroundJob.Kind.DOWNLOAD)
    active = (
        BackgroundJob.objects.filter(
            kind=BackgroundJob.Kind.DOWNLOAD,
            platform=game.platform,
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
            ],
            created_at__gte=timezone.now() - timedelta(hours=STALE_JOB_HOURS),
            data__game_id=game.pk,
        )
        .order_by("created_at")
        .first()
    )
    if active is not None:
        return active, False

    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.DOWNLOAD,
        platform=game.platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=f"Waiting to download {game.title}…",
        data={"game_id": game.pk, "release": release.as_dict()},
    )
    from apps.games.models import Game

    Game.objects.filter(pk=game.pk).update(status=Game.Status.DOWNLOADING)
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_torrent_download(game, release, client, user, *, reuse=False):
    """Queue a torrent that will be prepared with only one selected file."""
    from apps.downloadclients.models import DownloadItem
    from apps.downloadclients.qbittorrent import QBittorrentClient
    from apps.games.models import Game

    torrent_hash = QBittorrentClient._hash_from_url(release.url).lower()
    item = DownloadItem.objects.create(
        client=client,
        game=game,
        title=release.title[:255],
        target_file=release.filename[:1024],
        external_id=(torrent_hash or release.url)[:255],
        status=DownloadItem.Status.QUEUED,
        prepared=False,
        size_bytes=release.size or 0,
    )
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.DOWNLOAD,
        platform=game.platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=(
            f"Waiting to reuse torrent for {game.title}…"
            if reuse
            else f"Waiting to prepare torrent for {game.title}…"
        ),
        data={
            "mode": "torrent",
            "reuse": reuse,
            "game_id": game.pk,
            "release": release.as_dict(),
            "item_id": item.pk,
            "client_id": client.pk,
        },
    )
    Game.objects.filter(pk=game.pk).update(status=Game.Status.DOWNLOADING)
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, item


def _run_indexer_search(job_id: int) -> None:
    """Search every enabled indexer, saving partial results as they arrive."""
    close_old_connections()
    try:
        from apps.games.models import Game
        from apps.indexers.models import Indexer
        from apps.indexers.services import search_indexer

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        data = job.data or {}
        game = (
            Game.objects.select_related("platform")
            .filter(pk=data.get("game_id"))
            .first()
        )
        if game is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The game no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        indexer_entries = data.get("indexers") or []
        releases: list[dict] = []
        release_objects = []
        errors: list[str] = []
        statuses: dict[str, str] = {
            str(entry["id"]): "pending" for entry in indexer_entries
        }
        data.update(
            {
                "releases": releases,
                "errors": errors,
                "statuses": statuses,
                "current": "",
            }
        )
        job.status = BackgroundJob.Status.RUNNING
        job.started_at = job.started_at or timezone.now()
        job.message = f"Searching indexers for {game.title}…"
        job.progress_current = 0
        job.progress_total = len(indexer_entries)
        job.data = data
        job.save(
            update_fields=[
                "status",
                "started_at",
                "message",
                "progress_current",
                "progress_total",
                "data",
            ]
        )

        for entry in indexer_entries:
            name = entry.get("name") or "Indexer"
            key = str(entry["id"])
            data = job.data
            data["current"] = name
            data["statuses"][key] = "checking"
            job.data = data
            job.save(update_fields=["data"])

            try:
                indexer = Indexer.objects.filter(
                    pk=entry["id"], enabled=True
                ).first()
                if indexer is None:
                    raise RuntimeError("Indexer is no longer enabled.")
                found = search_indexer(indexer, game)
                if found:
                    release_objects.extend(found)
                    releases.extend(release.as_dict() for release in found)
                    statuses[key] = "done"
                else:
                    statuses[key] = "empty"
            except Exception as exc:  # noqa: BLE001 - keep other indexers
                errors.append(f"{name}: {exc}")
                statuses[key] = "error"

            data = job.data
            data["releases"] = releases
            data["errors"] = errors
            data["statuses"] = statuses
            data["current"] = ""
            job.data = data
            job.progress_current = min(
                job.progress_total, job.progress_current + 1
            )
            job.save(
                update_fields=[
                    "data",
                    "progress_current",
                ]
            )

        auto_selected = None
        if data.get("auto"):
            from apps.indexers.auto import choose_best_release, queue_release_download

            best = choose_best_release(game, release_objects)
            if best is not None:
                try:
                    _download_job, status = queue_release_download(
                        game, best, job.user
                    )
                except Exception as exc:  # noqa: BLE001 - report and continue
                    errors.append(f"Auto grab: {exc}")
                    status = "error"
                if status in {
                    "torrent_reuse",
                    "torrent_new",
                    "direct",
                }:
                    auto_selected = best.title
                elif status not in {
                    "queued",
                    "already",
                    "direct_running",
                }:
                    errors.append(
                        f"Auto grab: could not queue {best.title} ({status})."
                    )
            data = job.data
            data["auto_selected"] = auto_selected
            data["errors"] = errors
            job.data = data
            job.save(update_fields=["data"])

        job.status = BackgroundJob.Status.SUCCESS
        if auto_selected:
            job.message = (
                f"Automatic search queued the best match for {game.title}: "
                f"{auto_selected}"
            )
        elif data.get("auto"):
            job.message = (
                f"No suitable release was found for {game.title}."
            )
        else:
            job.message = (
                f"Found {len(releases)} release"
                f"{'' if len(releases) == 1 else 's'} for {game.title}."
            )
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            f"Indexer search finished: {game.title}",
            job.message,
            level=Notification.Level.SUCCESS,
            url=game.get_absolute_url(),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Indexer search job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Search failed: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Indexer search failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed search %s", job_id)
    finally:
        close_old_connections()


def start_indexer_search(
    game, user, *, auto: bool = False
) -> tuple[BackgroundJob, bool]:
    """Queue an indexer search for one game and return it immediately."""
    from apps.indexers.models import Indexer

    _expire_stale_jobs(game.platform, BackgroundJob.Kind.SEARCH)
    active = (
        BackgroundJob.objects.filter(
            kind=BackgroundJob.Kind.SEARCH,
            platform=game.platform,
            user=user,
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
            ],
            created_at__gte=timezone.now() - timedelta(hours=STALE_JOB_HOURS),
            data__game_id=game.pk,
            data__auto=auto,
        )
        .order_by("created_at")
        .first()
    )
    if active is not None:
        return active, False

    indexers = list(
        Indexer.objects.filter(enabled=True)
        .order_by("priority", "name")
        .values("id", "name")
    )
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.SEARCH,
        platform=game.platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=(
            f"Waiting for automatic search of {game.title}…"
            if auto
            else f"Waiting to search indexers for {game.title}…"
        ),
        data={
            "game_id": game.pk,
            "auto": auto,
            "indexers": indexers,
            "releases": [],
            "errors": [],
            "statuses": {str(entry["id"]): "pending" for entry in indexers},
            "current": "",
        },
        progress_total=len(indexers),
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _run_platform_auto_search(job_id: int) -> None:
    close_old_connections()
    try:
        from apps.downloadclients.models import DownloadItem
        from apps.games.models import Game
        from apps.indexers.auto import choose_best_release, queue_release_download
        from apps.indexers.models import Indexer
        from apps.indexers.services import search_indexer

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        platform = job.platform
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The platform no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        games = list(
            Game.objects.filter(
                platform=platform,
                status=Game.Status.MISSING,
                monitored=True,
            ).order_by("sort_title", "title")
        )
        indexers = list(
            Indexer.objects.filter(enabled=True).order_by("priority", "name")
        )
        counts = {"grabbed": 0, "no_release": 0, "queued": 0, "error": 0}
        job.status = BackgroundJob.Status.RUNNING
        job.started_at = job.started_at or timezone.now()
        job.progress_current = 0
        job.progress_total = len(games)
        job.data = {"counts": counts, "current": ""}
        job.message = f"Searching {len(games)} missing games…"
        job.save(
            update_fields=[
                "status",
                "started_at",
                "progress_current",
                "progress_total",
                "data",
                "message",
            ]
        )

        for game in games:
            job.data["current"] = game.title
            job.message = f"Searching {game.title}…"
            job.save(update_fields=["data", "message"])

            if game.files.exists() or DownloadItem.objects.filter(
                game=game
            ).exclude(status=DownloadItem.Status.FAILED).exists():
                counts["queued"] += 1
            else:
                releases = []
                for indexer in indexers:
                    try:
                        releases.extend(search_indexer(indexer, game))
                    except Exception:  # noqa: BLE001, S112 - try next indexer
                        continue
                best = choose_best_release(game, releases)
                if best is None:
                    counts["no_release"] += 1
                else:
                    try:
                        _job, status = queue_release_download(game, best, job.user)
                    except Exception:  # noqa: BLE001 - count and continue
                        counts["error"] += 1
                    else:
                        if status in {
                            "torrent_reuse",
                            "torrent_new",
                            "direct",
                        }:
                            counts["grabbed"] += 1
                        elif status in {
                            "queued",
                            "already",
                            "direct_running",
                        }:
                            counts["queued"] += 1
                        else:
                            counts["error"] += 1

            job.data["counts"] = counts
            job.progress_current += 1
            job.save(update_fields=["data", "progress_current"])

        job.status = BackgroundJob.Status.SUCCESS
        job.message = (
            f"Automatic search finished: {counts['grabbed']} queued, "
            f"{counts['queued']} already queued, "
            f"{counts['no_release']} without results, "
            f"{counts['error']} errors."
        )
        job.data["current"] = ""
        job.finished_at = timezone.now()
        job.save(
            update_fields=["status", "message", "data", "finished_at"]
        )
        notify(
            job.user,
            f"Automatic search finished: {platform.name}",
            job.message,
            level=(
                Notification.Level.WARNING
                if counts["error"]
                else Notification.Level.SUCCESS
            ),
            url=reverse("games:platform", args=[platform.pk]),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Automatic search job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Automatic search failed: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Automatic search failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed auto search %s", job_id)
    finally:
        close_old_connections()


def start_platform_auto_search(platform, user) -> tuple[BackgroundJob, bool]:
    _expire_stale_jobs(platform, BackgroundJob.Kind.AUTO_SEARCH)
    active = active_job(platform, BackgroundJob.Kind.AUTO_SEARCH)
    if active is not None:
        return active, False
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.AUTO_SEARCH,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=f"Waiting to search missing games for {platform.name}…",
        data={"counts": {"grabbed": 0, "no_release": 0, "queued": 0, "error": 0}},
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_library_scan(platform, user) -> tuple[BackgroundJob, bool]:
    """Queue a disk scan for a platform."""
    _expire_stale_jobs(platform, BackgroundJob.Kind.SCAN)
    active = active_job(platform, BackgroundJob.Kind.SCAN)
    if active is not None:
        return active, False

    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.SCAN,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=f"Waiting to scan {platform.name}…",
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True
