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
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.app_setting_cache import (
    disable_app_setting_cache,
    enable_app_setting_cache,
)
from apps.core.context import reset_current_user, set_current_user
from apps.core.db import close_old_connections, release_connection
from apps.core.import_history import (
    is_persisted_import_status,
    record_import_result,
)
from apps.core.models import (
    AppSetting,
    BackgroundJob,
    ImportCheckpoint,
    ImportItem,
    Notification,
)

logger = logging.getLogger(__name__)

STALE_JOB_HOURS = 6
IMPORT_ITEM_FLUSH_SIZE = 100
IMPORT_ITEM_FLUSH_SECONDS = 1.0


def _stale_job_hours(kind=None) -> int:
    if kind == BackgroundJob.Kind.IMPORT:
        return max(
            1,
            int(
                getattr(
                    settings,
                    "PRESERVARR_IMPORT_TIMEOUT_HOURS",
                    24,
                )
            ),
        )
    return max(
        1,
        int(getattr(settings, "PRESERVARR_STALE_JOB_HOURS", STALE_JOB_HOURS)),
    )


def _stale_job_cutoff(kind=None):
    return timezone.now() - timedelta(hours=_stale_job_hours(kind))


def _stale_job_message(kind=None) -> str:
    return _(
        "The job timed out after %(hours)s hours without finishing."
    ) % {"hours": _stale_job_hours(kind)}


def _within_stale_limit(now=None) -> Q:
    """Match active jobs whose kind-specific stale limit is not exceeded."""
    now = now or timezone.now()
    general_cutoff = now - timedelta(hours=_stale_job_hours())
    import_cutoff = now - timedelta(
        hours=_stale_job_hours(BackgroundJob.Kind.IMPORT)
    )
    return Q(
        kind=BackgroundJob.Kind.IMPORT,
        created_at__gte=import_cutoff,
    ) | (
        ~Q(kind=BackgroundJob.Kind.IMPORT)
        & Q(created_at__gte=general_cutoff)
    )
_worker_lock = threading.Lock()
_worker_threads: list[threading.Thread] = []
_download_sync_thread: threading.Thread | None = None
_webhook_thread: threading.Thread | None = None
_worker_wakeup = threading.Event()


def notify(
    user,
    title: str,
    message: str = "",
    *,
    level: str = Notification.Level.INFO,
    url: str = "",
    category: str = "",
) -> Notification | None:
    """Create a notification for ``user`` if there is a recipient."""
    if user is None:
        return None
    if category:
        try:
            profile = user.preservarr_profile
        except Exception:
            profile = None
        if profile is not None:
            from apps.core.health import ALERT_TYPES

            if category in ALERT_TYPES and not profile.notify_health:
                return None
            if category == "api" and not profile.notify_api:
                return None
    return Notification.objects.create(
        user=user,
        level=level,
        title=title,
        message=message,
        url=url,
        category=category,
    )


def _log_job_result(job_id: int) -> None:
    """Write the final report of a background task to the server log."""
    try:
        close_old_connections()
        job = (
            BackgroundJob.objects.select_related("platform")
            .filter(pk=job_id)
            .first()
        )
        if job is None or job.status not in {
            BackgroundJob.Status.SUCCESS,
            BackgroundJob.Status.ERROR,
            BackgroundJob.Status.CANCELLED,
        }:
            return
        message = " ".join(str(job.message or "").split())
        if not message:
            message = job.get_status_display()
        if job.status == BackgroundJob.Status.ERROR:
            logger.error(
                "Background task %s (#%s) failed: %s",
                job.label,
                job.pk,
                message,
            )
        elif job.status == BackgroundJob.Status.CANCELLED:
            logger.warning(
                "Background task %s (#%s) cancelled: %s",
                job.label,
                job.pk,
                message,
            )
        else:
            logger.info(
                "Background task %s (#%s) finished: %s",
                job.label,
                job.pk,
                message,
            )
    except Exception:  # pragma: no cover - logging must not break jobs
        logger.debug("Could not log result for background job %s", job_id)
    finally:
        close_old_connections()


def _mark_job_running(job, message, *, extra_fields=()):
    """Mark a queued or resumed job as running with one save."""
    if job.started_at is None:
        job.started_at = timezone.now()
    job.status = BackgroundJob.Status.RUNNING
    job.message = message
    job.save(
        update_fields=list(
            {"status", "started_at", "message", *extra_fields}
        )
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
        self._message: str | None = None
        self._data: dict | None = None
        self._last_activity = time.monotonic()

    def _touch(self) -> None:
        self._last_activity = time.monotonic()

    def touch(self) -> None:
        """Record import activity without changing counters or messages."""
        with self._lock:
            self._touch()

    def set_message(self, message: str) -> None:
        with self._lock:
            self._message = str(message or "")[:4000]
            self._touch()

    def set_data(self, data: dict | None) -> None:
        with self._lock:
            self._data = dict(data or {})
            self._touch()

    def update_data(self, **values) -> None:
        with self._lock:
            if self._data is None:
                self._data = {}
            self._data.update(values)
            self._touch()

    @property
    def message(self) -> str:
        with self._lock:
            return self._message or ""

    def idle_seconds(self) -> float:
        with self._lock:
            return max(0.0, time.monotonic() - self._last_activity)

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
            self._touch()

    def advance(self, amount: int = 1) -> None:
        with self._lock:
            self._current += max(0, int(amount))
            if self._total:
                self._current = min(self._current, self._total)
            self._touch()

    def _tick(self) -> None:
        while not self._stop.wait(1):
            self.flush()

    def flush(self) -> None:
        with self._lock:
            current = self._current
            total = self._total
            message = self._message
            data = dict(self._data) if self._data is not None else None
        updates = {
            "progress_current": current,
            "progress_total": total,
        }
        if message is not None:
            updates["message"] = message
        if data is not None:
            updates["data"] = data
        try:
            close_old_connections()
            BackgroundJob.objects.filter(
                pk=self.job_id, status=BackgroundJob.Status.RUNNING
            ).update(**updates)
        except Exception:  # the database may be busy or shutting down
            logger.debug("Could not flush progress for job %s", self.job_id)
        finally:
            close_old_connections()


def _cover_result_message(result: dict) -> str:
    parts = []
    if result.get("updated"):
        parts.append(
            ngettext(
                "%(count)s cover added or repaired",
                "%(count)s covers added or repaired",
                result["updated"],
            )
            % {"count": result["updated"]}
        )
    if result.get("broken"):
        parts.append(
            ngettext(
                "%(count)s broken cover removed",
                "%(count)s broken covers removed",
                result["broken"],
            )
            % {"count": result["broken"]}
        )
    if result.get("failed"):
        parts.append(
            ngettext(
                "%(count)s cover could not be downloaded",
                "%(count)s covers could not be downloaded",
                result["failed"],
            )
            % {"count": result["failed"]}
        )
    if not parts:
        return _("No missing or broken covers were found.")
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
            job.message = _("The platform no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        if job.status == BackgroundJob.Status.CANCELLED:
            return
        _mark_job_running(
            job,
            _("Updating covers for %(platform)s…") % {
                "platform": platform.name
            },
        )

        tracker.start()
        from apps.games.covers import update_platform_covers

        data = dict(job.data or {})
        only_missing = bool(data.get("only_missing"))
        done = set(data.get("done_ids") or [])
        previous = dict(data.get("counts") or {})

        def checkpoint(game_id):
            done.add(game_id)
            data["done_ids"] = sorted(done)
            job.data = data
            job.save(update_fields=["data"])

        result = update_platform_covers(
            platform,
            only_missing=only_missing,
            verify_existing=not only_missing,
            progress=tracker,
            cancel_check=lambda: _job_cancelled(job_id),
            skip_ids=done,
            on_game=checkpoint,
        )
        tracker.stop()

        if _job_cancelled(job_id) or result.get("error") == "cancelled":
            return

        for key in ("updated", "repaired", "broken", "failed"):
            result[key] = result.get(key, 0) + int(previous.get(key) or 0)
        result["checked"] = max(result.get("checked", 0), len(done))
        data.update(result)
        data["counts"] = {
            key: result.get(key, 0)
            for key in ("updated", "repaired", "broken", "failed")
        }

        if result.get("error") == "unsupported":
            job.status = BackgroundJob.Status.ERROR
            job.message = _("No cover source is available for %(platform)s.") % {
                "platform": platform.name
            }
            level = Notification.Level.WARNING
        elif result.get("error") == "disabled":
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Cover downloads are disabled in Settings.")
            level = Notification.Level.WARNING
        elif result.get("error"):
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "Could not download covers for %(platform)s: %(error)s"
            ) % {"platform": platform.name, "error": result["error"]}
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _cover_result_message(result)
            level = Notification.Level.SUCCESS

        job.data = data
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
            _("Cover update finished: %(platform)s") % {"platform": platform.name},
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
            job.message = _("Unexpected error: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Cover update failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed job %s", job_id)
    finally:
        close_old_connections()


def active_job(platform, kind) -> BackgroundJob | None:
    """Return a queued/running job of ``kind`` for a platform."""
    cutoff = _stale_job_cutoff(kind)
    return BackgroundJob.objects.filter(
        kind=kind,
        platform=platform,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
            BackgroundJob.Status.WAITING,
        ],
        created_at__gte=cutoff,
    ).first()


def active_cover_job(platform) -> BackgroundJob | None:
    return active_job(platform, BackgroundJob.Kind.COVERS)


# Kept for callers and tests written before the queue existed.
running_cover_job = active_cover_job


def active_jobs():
    """All queued or running jobs, oldest first."""
    return (
        BackgroundJob.objects.filter(
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
                BackgroundJob.Status.WAITING,
            ],
        )
        .filter(_within_stale_limit())
        .select_related("platform")
        .order_by("created_at")
    )


@dataclass(frozen=True)
class ActiveJobGroup:
    """Read-only summary shown in the notification panel.

    Background jobs stay individual so the worker can process them, but the
    UI groups jobs of the same kind on the same platform. Otherwise a platform
    search with dozens of ROMs fills the panel with identical entries.
    """

    pk: str
    label: str
    status: str
    progress_current: int
    progress_total: int
    percent: int
    detail: str = ""
    job_ids: tuple[int, ...] = ()


def group_active_jobs(jobs) -> list[ActiveJobGroup]:
    grouped: dict[tuple, list[BackgroundJob]] = {}
    for job in jobs:
        key = (
            (job.kind, job.platform_id)
            if job.platform_id is not None
            else ("job", job.pk)
        )
        grouped.setdefault(key, []).append(job)

    summaries = []
    for group in grouped.values():
        first = group[0]
        kind_label = _(first.get_kind_display())
        if first.platform_id is not None:
            label = f"{kind_label}: {first.platform.name}"
        else:
            label = kind_label

        current = sum(job.progress_current for job in group)
        total = sum(job.progress_total for job in group)
        if total:
            current = min(current, total)
            percent = min(100, round(current / total * 100))
        elif group:
            percent = round(sum(job.percent for job in group) / len(group))
        else:
            percent = 0
        running = [
            job for job in group if job.status == BackgroundJob.Status.RUNNING
        ]
        waiting = [
            job for job in group if job.status == BackgroundJob.Status.WAITING
        ]
        summaries.append(
            ActiveJobGroup(
                pk=(
                    f"{first.kind}-{first.platform_id}"
                    if first.platform_id is not None
                    else f"job-{first.pk}"
                ),
                label=label,
                status=(
                    BackgroundJob.Status.RUNNING
                    if running
                    else (
                        BackgroundJob.Status.WAITING
                        if waiting
                        else BackgroundJob.Status.QUEUED
                    )
                ),
                progress_current=current,
                progress_total=total,
                percent=percent,
                detail=(running[-1] if running else first).message,
                job_ids=tuple(job.pk for job in group),
            )
        )
    return summaries


def active_job_groups() -> list[ActiveJobGroup]:
    """Summaries for the app's own queue: search, preparation and import.

    Deliberately excludes the torrents currently downloading inside
    qBittorrent; those belong to the download queue page, not to the active
    background tasks.
    """
    return group_active_jobs(active_jobs())


def _expire_stale_jobs(platform, kind) -> None:
    cutoff = _stale_job_cutoff(kind)
    stale = BackgroundJob.objects.filter(
        kind=kind,
        platform=platform,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
            BackgroundJob.Status.WAITING,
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
        BackgroundJob.Kind.IMPORT: "Folder import",
        BackgroundJob.Kind.DAT_SYNC: "DAT update",
        BackgroundJob.Kind.CATALOGUE_RESET: "Catalogue reset",
        BackgroundJob.Kind.CATALOGUE_FILTER: "Catalogue filters",
        BackgroundJob.Kind.ROMM_SYNC: "RomM synchronisation",
        BackgroundJob.Kind.BACKUP: "Instance backup",
        BackgroundJob.Kind.HEALTH: "Health checks",
        BackgroundJob.Kind.INTEGRITY: "Library integrity",
        BackgroundJob.Kind.MAME_UPDATE: "MAME update",
    }.get(kind, "Background task")
    for job in stale:
        job.status = BackgroundJob.Status.ERROR
        job.message = _stale_job_message(job.kind)
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            _("%(label)s stopped: %(platform)s")
            % {"label": _(label), "platform": platform.name},
            job.message,
            level=Notification.Level.WARNING,
        )


HEAVY_JOB_KINDS = frozenset(
    {
        BackgroundJob.Kind.SCAN,
        BackgroundJob.Kind.IMPORT,
        BackgroundJob.Kind.DOWNLOAD,
        BackgroundJob.Kind.DAT_SYNC,
        BackgroundJob.Kind.CATALOGUE_RESET,
        BackgroundJob.Kind.ROMM_SYNC,
        BackgroundJob.Kind.BACKUP,
        BackgroundJob.Kind.INTEGRITY,
        BackgroundJob.Kind.MAME_UPDATE,
    }
)


def _worker_count() -> int:
    return max(1, int(getattr(settings, "PRESERVARR_WORKERS", 5)))


def _heavy_job_limit() -> int:
    return max(
        0, int(getattr(settings, "PRESERVARR_HEAVY_WORKERS", 1))
    )


def _try_lock(name: str):
    path = Path(settings.DATA_DIR) / name
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def _try_slot_lock(slot: int):
    return _try_lock(f"background_worker_{slot}.lock")


def _download_sync_loop() -> None:
    """Poll download clients in one process, shared by all web workers."""
    from apps.downloadclients.models import DownloadItem
    from apps.downloadclients.sync import sync_all
    from apps.downloadclients.wakeup import wait_download_sync

    descriptor = None
    active_interval = max(
        1,
        int(
            getattr(
                settings, "PRESERVARR_DOWNLOAD_SYNC_ACTIVE_INTERVAL", 10
            )
        ),
    )
    idle_interval = max(
        active_interval,
        int(getattr(settings, "PRESERVARR_DOWNLOAD_SYNC_IDLE_INTERVAL", 60)),
    )
    terminal_statuses = [
        DownloadItem.Status.COMPLETED,
        DownloadItem.Status.SKIPPED,
        DownloadItem.Status.FAILED,
    ]
    while True:
        if descriptor is None:
            descriptor = _try_lock("download_sync.lock")
            if descriptor is None:
                wait_download_sync(active_interval)
                continue
        try:
            close_old_connections()
            sync_all()
        except Exception:  # pragma: no cover - keep the worker alive
            logger.exception("Download sync worker failed")
        finally:
            release_connection()
        try:
            active = DownloadItem.objects.exclude(
                status__in=terminal_statuses
            ).exists()
        except Exception:  # pragma: no cover - database shutting down
            active = False
        finally:
            release_connection()
        wait_download_sync(active_interval if active else idle_interval)


def _webhook_loop() -> None:
    """Deliver queued external notifications from one process."""
    from apps.core.webhooks import process_pending

    descriptor = None
    interval = max(1, int(getattr(settings, "PRESERVARR_WEBHOOK_INTERVAL", 5)))
    while True:
        if descriptor is None:
            descriptor = _try_lock("webhook_worker.lock")
            if descriptor is None:
                time.sleep(interval)
                continue
        try:
            close_old_connections()
            process_pending()
        except Exception:  # pragma: no cover - keep the worker alive
            logger.exception("Webhook worker failed")
        finally:
            release_connection()
        time.sleep(interval)


def ensure_webhook_worker() -> None:
    """Start the external-notification worker once per process."""
    global _webhook_thread
    if "test" in sys.argv:
        return
    with _worker_lock:
        if _webhook_thread is not None and _webhook_thread.is_alive():
            return
        _webhook_thread = threading.Thread(
            target=_webhook_loop,
            name="preservarr-webhooks",
            daemon=True,
        )
        _webhook_thread.start()


def ensure_download_sync_worker() -> None:
    """Start the download polling loop once per process when enabled."""
    global _download_sync_thread
    if "test" in sys.argv:
        return
    if not getattr(settings, "PRESERVARR_DOWNLOAD_SYNC", True):
        return
    with _worker_lock:
        if (
            _download_sync_thread is not None
            and _download_sync_thread.is_alive()
        ):
            return
        _download_sync_thread = threading.Thread(
            target=_download_sync_loop,
            name="preservarr-download-sync",
            daemon=True,
        )
        _download_sync_thread.start()


def _release_slot_lock(descriptor) -> None:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def recover_orphaned_jobs() -> int:
    """Requeue jobs whose worker stopped sending heartbeats.

    Jobs older than their kind's stale limit are never claimed by the queue,
    so an interrupted one would stay "active" forever and block new work (for
    example a folder import). Close those instead of requeueing them.
    """
    now = timezone.now()
    timeout = max(
        30, int(getattr(settings, "PRESERVARR_WORKER_HEARTBEAT_SECONDS", 30))
    )
    active_statuses = [
        BackgroundJob.Status.QUEUED,
        BackgroundJob.Status.RUNNING,
        BackgroundJob.Status.WAITING,
    ]
    stale = BackgroundJob.objects.filter(
        status__in=active_statuses,
    ).filter(~_within_stale_limit(now))
    queued_stale = stale.filter(kind=BackgroundJob.Kind.IMPORT)
    queued_stale.update(
        status=BackgroundJob.Status.ERROR,
        message=_stale_job_message(BackgroundJob.Kind.IMPORT),
        finished_at=now,
        heartbeat_at=None,
    )
    others = stale.exclude(kind=BackgroundJob.Kind.IMPORT)
    others.update(
        status=BackgroundJob.Status.ERROR,
        message=_stale_job_message(),
        finished_at=now,
        heartbeat_at=None,
    )
    cutoff = now - timedelta(seconds=timeout * 2)
    orphaned = BackgroundJob.objects.filter(
        status=BackgroundJob.Status.RUNNING,
    ).filter(_within_stale_limit(now)).filter(
        Q(heartbeat_at__isnull=True)
        | Q(heartbeat_at__lt=cutoff)
    )
    count = orphaned.count()
    if count:
        orphaned.update(
            status=BackgroundJob.Status.QUEUED,
            heartbeat_at=None,
            message=_("Resuming the interrupted task…"),
        )
        logger.warning("Requeued %s interrupted background job(s)", count)
    return count


def _claim_next_job() -> int | None:
    while True:
        queryset = BackgroundJob.objects.filter(
            status=BackgroundJob.Status.QUEUED,
        ).filter(_within_stale_limit())
        # Keep IO-heavy work below its own limit so it cannot occupy every
        # worker and starve quick jobs (covers, metadata, searches).
        heavy_limit = _heavy_job_limit()
        running_heavy = BackgroundJob.objects.filter(
            status=BackgroundJob.Status.RUNNING,
            kind__in=HEAVY_JOB_KINDS,
        ).count()
        if running_heavy >= heavy_limit:
            queryset = queryset.exclude(kind__in=HEAVY_JOB_KINDS)
        job = queryset.order_by("created_at").first()
        if job is None:
            return None
        updated = BackgroundJob.objects.filter(
            pk=job.pk, status=BackgroundJob.Status.QUEUED
        ).update(
            status=BackgroundJob.Status.RUNNING,
            started_at=timezone.now(),
            heartbeat_at=timezone.now(),
        )
        if updated:
            return job.pk


def _job_cancelled(job_id: int) -> bool:
    return BackgroundJob.objects.filter(
        pk=job_id, status=BackgroundJob.Status.CANCELLED
    ).exists()


def _user_language(user) -> str:
    if user is not None:
        try:
            language = user.preservarr_profile.language
        except Exception:
            language = ""
        if language:
            return language
    return AppSetting.get_solo().language or "en"


def _heartbeat_loop(job_id: int, stop: threading.Event) -> None:
    interval = max(
        5, int(getattr(settings, "PRESERVARR_WORKER_HEARTBEAT_SECONDS", 30))
    )
    while not stop.wait(interval):
        try:
            close_old_connections()
            BackgroundJob.objects.filter(
                pk=job_id, status=BackgroundJob.Status.RUNNING
            ).update(heartbeat_at=timezone.now())
        except Exception:
            logger.debug("Could not update heartbeat for job %s", job_id)
        finally:
            release_connection()


def _run_job(job_id: int) -> None:
    """Dispatch a claimed job to its runner."""
    job = (
        BackgroundJob.objects.select_related("user")
        .filter(pk=job_id)
        .first()
    )
    if job is None:
        return
    logger.info(
        "Background task %s (#%s) started", job.label, job.pk
    )
    stop = threading.Event()
    heartbeat = threading.Thread(
        target=_heartbeat_loop,
        args=(job_id, stop),
        name=f"preservarr-heartbeat-{job_id}",
        daemon=True,
    )
    heartbeat.start()
    user_token = set_current_user(job.user)
    setting_token = enable_app_setting_cache()
    try:
        with translation.override(_user_language(job.user)):
            if job.kind == BackgroundJob.Kind.METADATA:
                _run_metadata_update(job_id)
            elif job.kind == BackgroundJob.Kind.SCAN:
                _run_library_scan(job_id)
            elif job.kind == BackgroundJob.Kind.DOWNLOAD:
                _run_game_download(job_id)
            elif job.kind == BackgroundJob.Kind.SEARCH:
                _run_indexer_search(job_id)
            elif job.kind == BackgroundJob.Kind.AUTO_SEARCH:
                _run_platform_auto_search(job_id)
            elif job.kind == BackgroundJob.Kind.IMPORT:
                _run_folder_import(job_id)
            elif job.kind == BackgroundJob.Kind.DAT_SYNC:
                _run_dat_sync(job_id)
            elif job.kind == BackgroundJob.Kind.ROMM_SYNC:
                _run_romm_sync(job_id)
            elif job.kind == BackgroundJob.Kind.CATALOGUE_RESET:
                _run_catalogue_reset(job_id)
            elif job.kind == BackgroundJob.Kind.CATALOGUE_FILTER:
                _run_catalogue_filter(job_id)
            elif job.kind == BackgroundJob.Kind.BACKUP:
                _run_backup(job_id)
            elif job.kind == BackgroundJob.Kind.HEALTH:
                _run_health_check(job_id)
            elif job.kind == BackgroundJob.Kind.INTEGRITY:
                _run_integrity_scan(job_id)
            elif job.kind == BackgroundJob.Kind.MAME_UPDATE:
                _run_mame_update(job_id)
            else:
                _run_cover_update(job_id)
    finally:
        reset_current_user(user_token)
        disable_app_setting_cache(setting_token)
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_catalogue_cache()
        stop.set()
        heartbeat.join(timeout=2)
        _close_unfinished_job(job_id)
        _finalize_job_metrics(job_id)
        if job.kind != BackgroundJob.Kind.DAT_SYNC:
            _log_job_result(job_id)


def _close_unfinished_job(job_id: int) -> None:
    """Never leave a job stuck in ``running`` after its runner returns.

    A runner that raises before recording its result, or one that is stopped
    without updating the row, would otherwise keep the task visible in the UI
    forever.
    """
    close_old_connections()
    try:
        BackgroundJob.objects.filter(
            pk=job_id, status=BackgroundJob.Status.RUNNING
        ).update(
            status=BackgroundJob.Status.ERROR,
            message=_("The task stopped unexpectedly."),
            finished_at=timezone.now(),
        )
    except Exception:  # pragma: no cover - database shutting down
        logger.exception("Could not close unfinished job %s", job_id)
    finally:
        close_old_connections()


def _job_metrics_from_data(job) -> tuple[int, int]:
    data = job.data if isinstance(job.data, dict) else {}
    counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    kind = job.kind
    files = 0
    byte_count = 0
    if kind in {
        BackgroundJob.Kind.COVERS,
        BackgroundJob.Kind.METADATA,
        BackgroundJob.Kind.IMPORT,
    }:
        files = int(data.get("checked") or 0)
    elif kind == BackgroundJob.Kind.SCAN:
        files = int(data.get("files_found") or counts.get("files_found") or 0)
    elif kind == BackgroundJob.Kind.INTEGRITY:
        files = int(job.progress_current or job.progress_total or 0)
    elif kind == BackgroundJob.Kind.ROMM_SYNC:
        files = int(
            counts.get("files_found") or counts.get("files_linked") or 0
        )
    elif kind == BackgroundJob.Kind.BACKUP:
        backup = data.get("backup") if isinstance(data.get("backup"), dict) else {}
        byte_count = int(backup.get("size") or 0)
        tree = backup.get("files") if isinstance(backup.get("files"), dict) else {}
        files = sum(
            int(value.get("files") or 0)
            for value in tree.values()
            if isinstance(value, dict)
        )
    elif kind == BackgroundJob.Kind.DOWNLOAD:
        mode = str(data.get("mode") or "")
        if mode in {"torrent", "torrent_batch", "download_batch"}:
            if job.status == BackgroundJob.Status.SUCCESS:
                files = (
                    1
                    if mode == "torrent"
                    else int(
                        len(data.get("entries") or [])
                        or job.progress_total
                        or 0
                    )
                )
        elif data.get("release"):
            if job.status == BackgroundJob.Status.SUCCESS:
                files = 1
            byte_count = int(job.progress_current or 0)
    return files, byte_count


def _finalize_job_metrics(job_id: int) -> None:
    """Record duration and processed work for a finished job."""
    try:
        close_old_connections()
        job = (
            BackgroundJob.objects.filter(pk=job_id)
            .only(
                "kind",
                "status",
                "started_at",
                "finished_at",
                "progress_current",
                "progress_total",
                "data",
                "duration_ms",
                "processed_files",
                "processed_bytes",
            )
            .first()
        )
        if job is None:
            return
        updates = {}
        if (
            job.started_at
            and job.finished_at
            and not job.duration_ms
        ):
            updates["duration_ms"] = max(
                0,
                int(
                    (job.finished_at - job.started_at).total_seconds()
                    * 1000
                ),
            )
        if not job.processed_files and not job.processed_bytes:
            files, byte_count = _job_metrics_from_data(job)
            if files:
                updates["processed_files"] = files
            if byte_count:
                updates["processed_bytes"] = byte_count
        if updates:
            BackgroundJob.objects.filter(pk=job_id).update(**updates)
    except Exception:  # pragma: no cover - metrics must not fail a job
        logger.debug("Could not finalize metrics for job %s", job_id)
    finally:
        close_old_connections()


def _queue_loop() -> None:
    while True:
        descriptor = None
        for slot in range(_worker_count()):
            descriptor = _try_slot_lock(slot)
            if descriptor is not None:
                break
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
            release_connection()
            _release_slot_lock(descriptor)

        if job_id is None:
            _worker_wakeup.wait(15)
            _worker_wakeup.clear()


def ensure_cover_worker() -> None:
    """Start the configured number of queue workers for this process."""
    if "test" in sys.argv:
        # Test databases must not be held open by daemon workers.
        return
    with _worker_lock:
        alive = [
            thread for thread in _worker_threads if thread.is_alive()
        ]
        _worker_threads[:] = alive
        while len(_worker_threads) < _worker_count():
            thread = threading.Thread(
                target=_queue_loop,
                name=f"preservarr-worker-{len(_worker_threads) + 1}",
                daemon=True,
            )
            thread.start()
            _worker_threads.append(thread)
    ensure_download_sync_worker()
    ensure_webhook_worker()
    from apps.library.watcher import ensure_watch_worker

    ensure_watch_worker()


def resume_background_workers() -> int:
    """Start the queue and requeue jobs left behind by a restart.

    Workers are created lazily when a job is enqueued, so a process that
    restarts while jobs are queued or running would otherwise leave them
    stuck forever. The WSGI/ASGI entry points call this on startup, and the
    importer calls it before refusing a new import so a stale "running" job
    cannot block the queue after a restart or a long suspend.
    """
    ensure_cover_worker()
    requeued = recover_orphaned_jobs()
    _worker_wakeup.set()
    return requeued


def start_cover_update(
    platform, user, *, only_missing: bool = False
) -> tuple[BackgroundJob, bool]:
    """Queue a cover update for the whole platform.

    ``only_missing`` limits the job to games without a local cover, which is
    what a library scan needs after discovering new files. Returns the job and
    whether it was newly queued. A second click while the same platform is
    queued or running reuses the existing job.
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
        message=_("Waiting to update covers for %(platform)s…") % {
            "platform": platform.name
        },
        data={"only_missing": only_missing},
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _metadata_result_message(result: dict) -> str:
    parts = []
    if result.get("updated"):
        parts.append(
            ngettext(
                "%(count)s game updated",
                "%(count)s games updated",
                result["updated"],
            )
            % {"count": result["updated"]}
        )
    if result.get("failed"):
        parts.append(
            _("%(count)s could not be updated") % {"count": result["failed"]}
        )
    if not parts:
        return _("Metadata is already up to date.")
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
            job.message = _("The platform no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        _mark_job_running(
            job,
            _("Updating metadata for %(platform)s…") % {
                "platform": platform.name
            },
        )

        tracker.start()
        from apps.games.metadata import update_platform_metadata

        data = dict(job.data or {})
        done = set(data.get("done_ids") or [])
        previous = dict(data.get("counts") or {})

        def checkpoint(game_id):
            done.add(game_id)
            data["done_ids"] = sorted(done)
            job.data = data
            job.save(update_fields=["data"])

        result = update_platform_metadata(
            platform,
            progress=tracker,
            skip_ids=done,
            on_game=checkpoint,
        )
        tracker.stop()

        for key in ("updated", "failed"):
            result[key] = result.get(key, 0) + int(previous.get(key) or 0)
        result["checked"] = max(result.get("checked", 0), len(done))
        data.update(result)
        data["counts"] = {
            key: result.get(key, 0) for key in ("updated", "failed")
        }

        error = result.get("error")
        if error == "not_configured":
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "The selected metadata provider is not configured. "
                "Check Settings."
            )
            level = Notification.Level.WARNING
        elif error == "unsupported":
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "The metadata provider has no system matching %(platform)s."
            ) % {"platform": platform.name}
            level = Notification.Level.WARNING
        elif error:
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "Could not update metadata for %(platform)s: %(error)s"
            ) % {"platform": platform.name, "error": error}
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _metadata_result_message(result)
            level = Notification.Level.SUCCESS

        job.data = data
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
            _("Metadata update finished: %(platform)s") % {"platform": platform.name},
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
            job.message = _("Unexpected error: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Metadata update failed"),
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
        message=_("Waiting to update metadata for %(platform)s…") % {
            "platform": platform.name
        },
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _scan_result_message(result: dict) -> str:
    parts = [
        _("%(count)s files indexed") % {"count": result.get("files_found", 0)},
        _("%(count)s new") % {"count": result.get("files_imported", 0)},
        _("%(count)s removed") % {"count": result.get("files_removed", 0)},
    ]
    if result.get("failed"):
        parts.append(
            _("%(count)s root(s) failed") % {"count": result["failed"]}
        )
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
            job.message = _("The platform no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        if job.status == BackgroundJob.Status.CANCELLED:
            return
        full = bool((job.data or {}).get("full"))
        data = dict(job.data or {})
        done_roots = set(data.get("done_roots") or [])
        previous = dict(data.get("counts") or {})
        _mark_job_running(
            job,
            _("Scanning library for %(platform)s…") % {
                "platform": platform.name
            },
        )

        tracker.start()
        from apps.library.services import scan_platform

        def checkpoint(root_id):
            done_roots.add(root_id)
            data["done_roots"] = sorted(done_roots)
            job.data = data
            job.save(update_fields=["data"])

        # Cover downloads can take minutes and used to keep the scan job
        # "running" long after every file had been indexed. The scan only
        # indexes files; covers are queued as their own job afterwards.
        result = scan_platform(
            platform,
            fetch_covers=False,
            full=full,
            progress=tracker,
            cancel_check=lambda: _job_cancelled(job_id),
            skip_root_ids=done_roots,
            on_root=checkpoint,
        )
        tracker.stop()
        if _job_cancelled(job_id) or result.get("cancelled"):
            _catalogue_reset_scan_finished(job, cancelled=True)
            return

        for key in (
            "roots",
            "files_found",
            "files_imported",
            "files_removed",
            "failed",
        ):
            result[key] = result.get(key, 0) + int(previous.get(key) or 0)
        data.update(result)
        data["counts"] = {
            key: result.get(key, 0)
            for key in (
                "roots",
                "files_found",
                "files_imported",
                "files_removed",
                "failed",
            )
        }

        if result["roots"] and result["failed"] == result["roots"]:
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "Could not scan %(platform)s. Check that its folder exists."
            ) % {"platform": platform.name}
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _scan_result_message(result)
            level = (
                Notification.Level.WARNING
                if result["failed"]
                else Notification.Level.SUCCESS
            )

        data["full"] = full
        job.data = data
        job.finished_at = timezone.now()
        job.save(
            update_fields=["status", "message", "data", "finished_at"]
        )
        notify(
            job.user,
            _("Library scan finished: %(platform)s") % {"platform": platform.name},
            job.message,
            level=level,
            url=reverse("games:platform", args=[platform.pk]),
        )
        if result.get("files_imported"):
            # New files may need a cover. Queue that as a separate job so the
            # scan is already finished and the queue can move on.
            try:
                start_cover_update(platform, job.user, only_missing=True)
            except Exception:  # covers must never fail a finished scan
                logger.exception(
                    "Could not queue covers for platform %s", platform.pk
                )
        _catalogue_reset_scan_finished(job)
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Library scan job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Unexpected error: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Library scan failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
            _catalogue_reset_scan_finished(job)
        except Exception:
            logger.exception("Could not record failed job %s", job_id)
    finally:
        close_old_connections()


def _move_watch_sources(
    root: Path, items, processed_name: str, *, job=None
) -> int:
    """Move successfully imported watch-folder sources out of the inbox."""
    processed_dir = root / (processed_name or "_processed")
    moved = 0
    history_rows = []
    for item in items or []:
        if item.get("status") != "imported":
            continue
        source = Path(str(item.get("path") or ""))
        if not source.is_file():
            continue
        try:
            relative = source.relative_to(root)
        except ValueError:
            continue
        if relative.parts and relative.parts[0] == processed_name:
            continue
        destination = processed_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        counter = 2
        while destination.exists():
            destination = processed_dir / relative.with_name(
                f"{relative.stem}-{counter}{relative.suffix}"
            )
            counter += 1
        shutil.move(str(source), str(destination))
        moved += 1
        if job is not None:
            history_rows.append(
                ImportItem(
                    job=job,
                    path=str(source),
                    file_name=source.name[:512],
                    destination=str(destination),
                    game=str(item.get("game") or "")[:512],
                    platform=str(item.get("platform") or "")[:255],
                    status=ImportItem.Status.MOVED,
                    message=_("Moved to the processed folder."),
                    processed=True,
                )
            )
    if history_rows:
        ImportItem.objects.bulk_create(history_rows, batch_size=500)
    return moved


def _start_import_stall_watchdog(
    job_id: int,
    tracker: ProgressTracker,
    stop: threading.Event,
    stalled: threading.Event,
):
    """Mark an import as failed when no file makes progress for too long."""
    timeout = max(
        0.1,
        float(
            getattr(settings, "PRESERVARR_IMPORT_STALL_SECONDS", 900)
        ),
    )
    interval = max(0.1, min(15.0, timeout / 4))
    stall_title = _("Folder import stalled")
    stall_template = _(
        "Import stopped responding (no progress for %(seconds)s seconds). "
        "Last activity: %(file)s. The source path may be unavailable or the "
        "network share disconnected."
    )

    def watch() -> None:
        while not stop.wait(interval):
            idle = tracker.idle_seconds()
            if idle < timeout:
                continue
            current_file = tracker.message or _("unknown file")
            message = stall_template % {
                "seconds": max(1, round(idle)),
                "file": current_file,
            }
            try:
                close_old_connections()
                updated = BackgroundJob.objects.filter(
                    pk=job_id, status=BackgroundJob.Status.RUNNING
                ).update(
                    status=BackgroundJob.Status.ERROR,
                    message=message[:4000],
                    finished_at=timezone.now(),
                )
                if updated:
                    stalled.set()
                    job = (
                        BackgroundJob.objects.filter(pk=job_id)
                        .select_related("user")
                        .first()
                    )
                    if job is not None:
                        notify(
                            job.user,
                            stall_title,
                            message,
                            level=Notification.Level.ERROR,
                            url=f"{reverse('importer:index')}?job={job_id}",
                        )
                    logger.error(
                        "Folder import job %s stalled: %s", job_id, message
                    )
            except Exception:  # pragma: no cover - watchdog must stay quiet
                logger.exception(
                    "Could not record stalled folder import %s", job_id
                )
            finally:
                release_connection()
            return

    thread = threading.Thread(
        target=watch,
        name=f"preservarr-import-watch-{job_id}",
        daemon=True,
    )
    thread.start()
    return thread


def _run_folder_import(job_id: int) -> None:
    """Import a mixed folder into all managed platforms by CRC."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    stalled = threading.Event()
    stall_stop = threading.Event()
    watchdog = None
    try:
        from apps.library.folder_import import import_folder

        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        data = dict(job.data or {})
        # Older versions stored every file item and the processed path list in
        # this JSON column. Drop those keys so a resumed job shrinks the row
        # immediately; file details and completion state now live in rows.
        data.pop("items", None)
        data.pop("processed", None)
        path = Path(str(data.get("path") or ""))
        mode = data.get("mode") or "copy"
        dry_run = bool(data.get("dry_run"))
        watch = bool(data.get("watch_folder"))
        processed = set(
            ImportCheckpoint.objects.filter(job_id=job.pk).values_list(
                "path", flat=True
            )
        )
        tracker.set_data(data)
        if not path.is_dir():
            job.status = BackgroundJob.Status.ERROR
            job.message = _("The import folder does not exist.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        job.data = data
        if dry_run:
            running_message = _("Previewing files from %(path)s…") % {
                "path": path
            }
        elif processed:
            running_message = _("Resuming import from %(path)s…") % {
                "path": path
            }
        else:
            running_message = _("Importing files from %(path)s…") % {
                "path": path
            }
        _mark_job_running(
            job,
            running_message,
            extra_fields=("data",),
        )

        pending_items: list[dict] = []
        pending_checkpoints: list[str] = []
        live_counts = {
            "ready": 0,
            "imported": 0,
            "skipped": 0,
            "duplicates": 0,
            "unmatched": 0,
            "failed": 0,
            "auto_completed": 0,
        }
        last_flush = [time.monotonic()]

        def flush_items() -> None:
            if not pending_items and not pending_checkpoints:
                return
            batch = list(pending_items)
            pending_items.clear()
            checkpoint_paths = list(
                dict.fromkeys(
                    str(path) for path in pending_checkpoints if path
                )
            )
            pending_checkpoints.clear()
            # History rows are per action: one source file can feed several
            # games or platforms. A retried action updates its previous row.
            persisted_actions = {}
            nonpersisted_actions = set()
            for item in batch:
                source_path = str(item.get("path") or "")
                platform_name = str(item.get("platform") or "")[:255]
                game_title = str(item.get("game") or "")[:512]
                key = (source_path, platform_name, game_title)
                if is_persisted_import_status(item.get("status")):
                    persisted_actions[key] = item
                    nonpersisted_actions.discard(key)
                elif key not in persisted_actions:
                    nonpersisted_actions.add(key)
            rows = []
            for (
                source_path,
                platform_name,
                game_title,
            ), item in persisted_actions.items():
                status = str(item.get("status") or "")
                rows.append(
                    ImportItem(
                        job_id=job.pk,
                        path=source_path,
                        destination=str(item.get("destination") or ""),
                        file_name=str(item.get("file") or "")[:512],
                        game=game_title,
                        platform=platform_name,
                        status=status,
                        message=str(item.get("message") or ""),
                        # Failed files stay retryable when a job is resumed.
                        processed=status != ImportItem.Status.FAILED,
                    )
                )
            if (
                not rows
                and not checkpoint_paths
                and not persisted_actions
                and not nonpersisted_actions
            ):
                return
            with transaction.atomic():
                replace_keys = set(persisted_actions) | nonpersisted_actions
                if replace_keys:
                    paths = {key[0] for key in replace_keys}
                    existing = ImportItem.objects.filter(
                        job_id=job.pk, path__in=paths
                    ).values_list(
                        "pk",
                        "path",
                        "platform",
                        "game",
                        "status",
                    )
                    delete_ids = []
                    for (
                        pk,
                        source_path,
                        platform_name,
                        game_title,
                        existing_status,
                    ) in existing:
                        key = (source_path, platform_name, game_title)
                        if key in persisted_actions or (
                            key in nonpersisted_actions
                            and existing_status == ImportItem.Status.FAILED
                        ):
                            delete_ids.append(pk)
                    if delete_ids:
                        ImportItem.objects.filter(
                            pk__in=delete_ids
                        ).delete()
                if rows:
                    ImportItem.objects.bulk_create(rows, batch_size=500)
                if checkpoint_paths and not dry_run:
                    ImportCheckpoint.objects.bulk_create(
                        [
                            ImportCheckpoint(job_id=job.pk, path=path)
                            for path in checkpoint_paths
                        ],
                        batch_size=500,
                        ignore_conflicts=True,
                    )
            last_flush[0] = time.monotonic()

        def maybe_flush() -> None:
            pending = len(pending_items) + len(pending_checkpoints)
            if not pending:
                return
            if (
                pending >= IMPORT_ITEM_FLUSH_SIZE
                or time.monotonic() - last_flush[0]
                >= IMPORT_ITEM_FLUSH_SECONDS
            ):
                flush_items()

        def on_item(item):
            status = str(item.get("status") or "")
            counter_key = (
                "duplicates" if status == "duplicate" else status
            )
            if counter_key in live_counts:
                live_counts[counter_key] += 1
                tracker.update_data(
                    **{counter_key: live_counts[counter_key]}
                )
            # Preview runs only need aggregate counters. Ignored folder-import
            # results stay out of history, but still replace older failed rows
            # for the same action when a path is retried.
            if dry_run:
                return
            pending_items.append(item)
            maybe_flush()

        def on_path_done(source_path):
            if dry_run:
                return
            pending_checkpoints.append(str(source_path))
            maybe_flush()

        tracker.start()
        watchdog = _start_import_stall_watchdog(
            job_id, tracker, stall_stop, stalled
        )
        try:
            result = import_folder(
                path,
                progress=tracker,
                cancel_check=lambda: stalled.is_set()
                or _job_cancelled(job_id),
                on_item=on_item,
                on_path_done=on_path_done,
                mode=mode,
                skip_paths=set(processed),
                dry_run=dry_run,
            )
        finally:
            stall_stop.set()
            if watchdog is not None:
                watchdog.join(timeout=1)
            flush_items()
        tracker.stop()
        if stalled.is_set() or _job_cancelled(job_id):
            return

        error = result.get("error")
        if error == "not_found":
            job.status = BackgroundJob.Status.ERROR
            job.message = _("The import folder does not exist.")
        elif error == "no_platforms":
            job.status = BackgroundJob.Status.ERROR
            job.message = _("No managed platforms are configured.")
        elif error == "no_dat":
            job.status = BackgroundJob.Status.ERROR
            job.message = _("No platform DAT hashes are available.")
        else:
            job.status = BackgroundJob.Status.SUCCESS
            if dry_run:
                job.message = _(
                    "Preview: %(ready)s ready, %(duplicates)s duplicate(s), "
                    "unmatched %(unmatched)s, failed %(failed)s."
                ) % {
                    "ready": result.get("ready", 0),
                    "duplicates": result.get("duplicates", 0),
                    "unmatched": result["unmatched"],
                    "failed": result["failed"],
                }
            else:
                job.message = _(
                    "Imported %(imported)s files, skipped %(skipped)s, "
                    "unmatched %(unmatched)s, failed %(failed)s."
                ) % {
                    "imported": result["imported"],
                    "skipped": result["skipped"],
                    "unmatched": result["unmatched"],
                    "failed": result["failed"],
                }
                duplicates = result.get("duplicates", 0)
                if duplicates:
                    job.message += " " + ngettext(
                        "%(count)s duplicate skipped.",
                        "%(count)s duplicates skipped.",
                        duplicates,
                    ) % {"count": duplicates}
                auto_completed = result.get("auto_completed", 0)
                if auto_completed:
                    job.message += " " + ngettext(
                        "%(count)s set auto-completed.",
                        "%(count)s sets auto-completed.",
                        auto_completed,
                    ) % {"count": auto_completed}
            warnings = len(result.get("warnings") or [])
            if warnings:
                job.message += " " + ngettext(
                    "%(count)s warning.",
                    "%(count)s warnings.",
                    warnings,
                ) % {"count": warnings}
            playlists = len(result.get("playlists") or [])
            if playlists:
                job.message += " " + ngettext(
                    "%(count)s playlist created.",
                    "%(count)s playlists created.",
                    playlists,
                ) % {"count": playlists}
            if watch and not dry_run:
                processed_name = (
                    AppSetting.get_solo().watch_folder_processed
                    or "_processed"
                )
                watch_items = list(
                    ImportItem.objects.filter(
                        job_id=job.pk, status=ImportItem.Status.IMPORTED
                    ).values("status", "path", "game", "platform")
                )
                moved = _move_watch_sources(
                    path, watch_items, processed_name, job=job
                )
                if moved:
                    job.message += " " + ngettext(
                        "%(count)s source file moved to the processed folder.",
                        "%(count)s source files moved to the processed folder.",
                        moved,
                    ) % {"count": moved}
        if job.status == BackgroundJob.Status.SUCCESS:
            ImportCheckpoint.objects.filter(job_id=job.pk).delete()
        job.data = {**data, **result}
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
            _("Import preview finished")
            if dry_run
            else _("Folder import finished"),
            job.message,
            level=(
                Notification.Level.WARNING
                if result.get("failed") or result.get("error")
                else Notification.Level.SUCCESS
            ),
            url=f"{reverse('importer:index')}?job={job.pk}",
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Folder import job %s failed", job_id)
        stall_stop.set()
        if watchdog is not None:
            watchdog.join(timeout=1)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Folder import failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Folder import failed"),
                job.message,
                level=Notification.Level.ERROR,
                url=f"{reverse('importer:index')}?job={job.pk}",
            )
        except Exception:
            logger.exception("Could not record failed import %s", job_id)
    finally:
        stall_stop.set()
        if watchdog is not None:
            watchdog.join(timeout=1)
        close_old_connections()


def start_folder_import(
    path: str,
    user,
    mode: str = "copy",
    *,
    dry_run: bool = False,
    watch: bool = False,
) -> BackgroundJob:
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.IMPORT,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=(
            _("Waiting to preview files from %(path)s…")
            if dry_run
            else _("Waiting to import files from %(path)s…")
        )
        % {"path": path},
        data={
            "path": path,
            "mode": mode,
            "dry_run": dry_run,
            "watch_folder": watch,
        },
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job


def _prepare_torrent_item(
    item,
    release,
    client,
    *,
    reuse: bool,
    wait: bool = True,
    torrent_client=None,
) -> bool:
    """Add/reuse a torrent and leave only the requested file enabled.

    A new torrent is added stopped with qBittorrent's ``MetadataReceived``
    stop condition: qBittorrent pauses it by itself as soon as the file list
    is known, so no payload is downloaded before the target file is selected.
    An existing torrent is never paused or re-added; only its target file is
    raised to priority 1.

    With ``wait=False`` the preparation is finished by the download sync on a
    later pass, which keeps a platform batch from blocking on slow magnets.
    """
    from apps.downloadclients.factory import client_for
    from apps.downloadclients.models import DownloadItem
    from apps.downloadclients.qbittorrent import (
        QBittorrentError,
        QBittorrentUnavailable,
    )

    # The sync loop may have marked the item failed before this preparation
    # had a chance to select the file. Reset it now.
    item.status = DownloadItem.Status.QUEUED
    item.error = ""
    item.save(update_fields=["status", "error", "updated_at"])

    filename = release.filename or release.title
    try:
        if torrent_client is None:
            torrent_client = client_for(client)
        torrent_hash = torrent_client._hash_from_url(release.url)
        if not wait and not torrent_hash:
            # Without a hash we cannot select files: add it normally.
            torrent_client.add_torrent(
                release.url, category=client.category
            )
            selected, added, prepared = "", True, True
        else:
            selected, added = torrent_client.prepare_torrent(
                release.url,
                filename,
                category=client.category,
                wait=wait,
            )
            prepared = bool(selected) or wait
        item.selective = added
        if selected:
            item.target_file = selected[:1024]
    except QBittorrentUnavailable as exc:
        # Connection problems are not download failures. Keep the item queued
        # so the next sync/batch pass can retry it.
        item.status = DownloadItem.Status.QUEUED
        item.error = f"qBittorrent unavailable: {exc}"[:255]
        item.save(update_fields=["status", "error", "updated_at"])
        if wait:
            raise
        return False
    except QBittorrentError as exc:
        from apps.downloadclients.sync import is_retryable_torrent_error

        item.record_failure(
            exc, retryable=is_retryable_torrent_error(exc)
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
        raise

    if prepared:
        item.prepared = True
        item.save(
            update_fields=[
                "prepared",
                "selective",
                "target_file",
                "updated_at",
            ]
        )
    else:
        item.save(
            update_fields=["selective", "target_file", "updated_at"]
        )
    return prepared


def _run_torrent_download(job_id: int) -> None:
    """Add a torrent paused, select only the requested file and resume it."""
    close_old_connections()
    try:
        from apps.downloadclients.models import DownloadClient, DownloadItem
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

        release = Release(**data["release"])
        reuse = bool(data.get("reuse"))
        _mark_job_running(
            job,
            _("Adding another file from the existing torrent for %(game)s…")
            % {"game": game.title}
            if reuse
            else _("Preparing torrent for %(game)s…") % {"game": game.title},
        )

        _prepare_torrent_item(item, release, client, reuse=reuse)
        job.status = BackgroundJob.Status.SUCCESS
        job.message = (
            _("Added another file to the existing torrent for %(game)s.")
            % {"game": game.title}
            if reuse
            else _(
                "Torrent added for %(game)s; only the selected file will "
                "download."
            )
            % {"game": game.title}
        )
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            _("Torrent queued: %(game)s") % {"game": game.title},
            job.message,
            level=Notification.Level.SUCCESS,
            url=game.get_absolute_url(),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Torrent download job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Torrent preparation failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Torrent preparation failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed torrent %s", job_id)
    finally:
        close_old_connections()


def _download_direct_item(game, release, progress=None, *, job=None):
    """Download one direct release and import it into the game's platform."""
    from apps.indexers.downloads import download_release
    from apps.library.importing import import_source

    path = download_release(game, release, progress=progress)
    result = import_source(path, game)
    record_import_result(
        source=path, game=game, result=result, job=job
    )
    if not result.written and not result.skipped:
        detail = "; ".join(result.errors) or "no importable ROM files found"
        raise RuntimeError(detail)
    if not result.errors:
        path.unlink(missing_ok=True)
    return result


def _run_download_batch(job_id: int) -> None:
    """Process every release queued by one platform automatic search.

    A platform search can queue dozens of releases at once. Creating one
    background job per game caused a burst of identical "Game download"
    entries and one notification per ROM. This single job processes them
    together, advances once per game and reports one aggregated result.
    """
    close_old_connections()
    try:
        from apps.downloadclients.factory import client_for
        from apps.downloadclients.models import DownloadItem
        from apps.downloadclients.qbittorrent import (
            STOP_AFTER_METADATA,
            QBittorrentError,
            QBittorrentUnavailable,
        )
        from apps.games.models import Game
        from apps.indexers.services import Release

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        entries = list((job.data or {}).get("items") or [])
        data = dict(job.data or {})
        next_index = max(1, int(data.get("next_index") or 1))
        counts = {
            "queued": 0,
            "downloaded": 0,
            "pending": 0,
            "failed": 0,
            **dict(data.get("counts") or {}),
        }
        queued = int(counts.get("queued") or 0)
        downloaded = int(counts.get("downloaded") or 0)
        pending = int(counts.get("pending") or 0)
        errors: list[str] = list(data.get("errors") or [])
        pending_ids: set[int] = set(data.get("pending_ids") or [])
        torrent_clients: dict[int, object] = {}

        job.progress_current = min(len(entries), max(0, next_index - 1))
        job.progress_total = len(entries)
        _mark_job_running(
            job,
            ngettext(
                "Processing %(count)s download…",
                "Processing %(count)s downloads…",
                len(entries),
            )
            % {"count": len(entries)},
            extra_fields=("progress_current", "progress_total"),
        )

        for index, entry in enumerate(entries, start=1):
            if index < next_index:
                continue
            if _job_cancelled(job_id):
                return
            mode = entry.get("mode") or (
                "torrent" if entry.get("item_id") else "direct"
            )
            label = f"download {index}"
            try:
                release = Release(**entry["release"])
                label = release.title
                if mode == "torrent":
                    item = (
                        DownloadItem.objects.select_related("client", "game")
                        .filter(pk=entry.get("item_id"))
                        .first()
                    )
                    if item is None or item.client is None:
                        raise RuntimeError("The queue item no longer exists.")
                    torrent_client = torrent_clients.get(item.client_id)
                    if torrent_client is None:
                        torrent_client = client_for(item.client)
                        torrent_clients[item.client_id] = torrent_client
                    prepared = _prepare_torrent_item(
                        item,
                        release,
                        item.client,
                        reuse=bool(entry.get("reuse")),
                        wait=False,
                        torrent_client=torrent_client,
                    )
                    queued += 1
                    if not prepared:
                        pending_ids.add(item.pk)
                elif mode == "direct":
                    game = (
                        Game.objects.select_related("platform")
                        .filter(pk=entry.get("game_id"))
                        .first()
                    )
                    if game is None:
                        raise RuntimeError("The game no longer exists.")
                    _download_direct_item(game, release, job=job)
                    downloaded += 1
                else:
                    raise RuntimeError(f"Unknown download mode: {mode}")
            except Exception as exc:  # noqa: BLE001 - keep other downloads
                errors.append(f"{label}: {exc}")
            job.message = _("Processing downloads… %(index)s/%(total)s") % {
                "index": index,
                "total": len(entries),
            }
            next_index = index + 1
            data.update(
                {
                    "next_index": next_index,
                    "counts": {
                        "queued": queued,
                        "downloaded": downloaded,
                        "pending": len(pending_ids),
                        "failed": len(errors),
                    },
                    "errors": errors,
                    "pending_ids": sorted(pending_ids),
                }
            )
            job.data = data
            job.progress_current = index
            job.save(
                update_fields=["message", "data", "progress_current"]
            )

        # Notify as soon as the releases have been added/direct downloads have
        # finished. Waiting for every magnet's metadata delayed this feedback
        # for minutes and made the app look idle.
        platform = job.platform
        if downloaded and not queued:
            action = _("Downloads finished")
        elif queued and not downloaded:
            action = _("Downloads queued")
        else:
            action = _("Downloads started")
        early = []
        if downloaded:
            early.append(
                _("%(count)s downloaded") % {"count": downloaded}
            )
        if queued:
            early.append(
                ngettext(
                    "%(count)s torrent queued",
                    "%(count)s torrents queued",
                    queued,
                )
                % {"count": queued}
            )
        if errors:
            early.append(_("%(count)s failed") % {"count": len(errors)})
        notify(
            job.user,
            _("%(action)s: %(platform)s")
            % {"action": action, "platform": platform.name}
            if platform
            else action,
            _("%(details)s.") % {
                "details": ", ".join(early) or _("Nothing to process")
            },
            level=(
                Notification.Level.WARNING
                if errors
                else Notification.Level.SUCCESS
            ),
            url=(
                reverse("games:platform", args=[platform.pk])
                if platform
                else reverse("downloads:queue")
            ),
        )

        if pending_ids:
            # Metadata for magnets is resolved asynchronously. Poll all
            # pending torrents together instead of blocking ~2 minutes on
            # each one before adding the next.
            pending_entries = {
                entry.get("item_id"): entry
                for entry in entries
                if entry.get("item_id") in pending_ids
            }
            deadline = time.monotonic() + int(
                getattr(
                    settings,
                    "PRESERVARR_QBITTORRENT_METADATA_TIMEOUT",
                    120,
                )
            )
            while pending_ids and time.monotonic() < deadline:
                if _job_cancelled(job_id):
                    return
                item_map = {
                    item.pk: item
                    for item in DownloadItem.objects.select_related("client")
                    .filter(pk__in=pending_ids)
                }
                by_client: dict[int, list] = {}
                for item in item_map.values():
                    if item.client is not None:
                        by_client.setdefault(item.client_id, []).append(item)
                for client_id, group in by_client.items():
                    torrent_client = torrent_clients.get(client_id)
                    if torrent_client is None:
                        torrent_client = client_for(group[0].client)
                        torrent_clients[client_id] = torrent_client
                    try:
                        torrents = torrent_client.torrents(
                            hashes=[item.external_id for item in group]
                        )
                    except QBittorrentError:
                        continue
                    by_hash = {
                        str(torrent.get("hash") or "").lower(): torrent
                        for torrent in torrents
                    }
                    # Prepare the items that own a new torrent first. They
                    # disable the unused files before any shared item starts
                    # the torrent, so no other item's target gets disabled.
                    for item in sorted(
                        group, key=lambda value: (not value.selective, value.pk)
                    ):
                        entry = pending_entries.get(item.pk) or {}
                        torrent = by_hash.get(
                            (item.external_id or "").lower()
                        )
                        if torrent is None and entry.get("release"):
                            # A previous add may have failed because the
                            # connection dropped. Retry it quietly.
                            try:
                                torrent_client.add_torrent(
                                    entry["release"]["url"],
                                    category=item.client.category,
                                    stop_condition=STOP_AFTER_METADATA,
                                )
                            except QBittorrentError:
                                # The torrent is already there. Keep the
                                # current ownership flag: if Preservarr added
                                # it moments ago it is still ours and the
                                # unused files must be disabled.
                                continue
                            else:
                                item.selective = True
                                item.save(
                                    update_fields=["selective", "updated_at"]
                                )
                            continue
                        if torrent is None:
                            continue
                        if not int(torrent.get("size") or 0):
                            # qBittorrent is still resolving the metadata.
                            # The MetadataReceived stop condition pauses it
                            # by itself, so we never start it manually here.
                            continue
                        try:
                            selected = torrent_client.select_file_now(
                                item.external_id,
                                item.target_file,
                                disable_others=item.selective,
                            )
                            if selected:
                                item.target_file = selected[:1024]
                                item.prepared = True
                                item.save(
                                    update_fields=[
                                        "prepared",
                                        "target_file",
                                        "updated_at",
                                    ]
                                )
                                pending_ids.discard(item.pk)
                        except QBittorrentUnavailable:
                            continue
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
                                pending_ids.discard(item.pk)
                remaining = len(pending_ids)
                data["pending_ids"] = sorted(pending_ids)
                job.data = data
                job.message = _(
                    "Waiting for torrent metadata for %(count)s torrents…"
                ) % {"count": remaining}
                job.save(update_fields=["data", "message"])
                if pending_ids:
                    time.sleep(2)
            pending = len(pending_ids)

        failed = len(errors)
        completed = queued + downloaded
        job.data = {
            **data,
            "next_index": len(entries),
            "counts": {
                "queued": queued,
                "downloaded": downloaded,
                "pending": pending,
                "failed": failed,
            },
            "errors": errors,
            "pending_ids": sorted(pending_ids),
        }
        job.status = (
            BackgroundJob.Status.ERROR
            if failed and not completed
            else BackgroundJob.Status.SUCCESS
        )
        parts = []
        if downloaded:
            parts.append(
                _("%(count)s downloaded") % {"count": downloaded}
            )
        if queued:
            parts.append(
                ngettext(
                    "%(count)s torrent queued",
                    "%(count)s torrents queued",
                    queued,
                )
                % {"count": queued}
            )
        if pending:
            parts.append(
                _("%(count)s waiting for metadata") % {"count": pending}
            )
        if failed:
            parts.append(_("%(count)s failed") % {"count": failed})
        job.message = _("%(details)s.") % {
            "details": ", ".join(parts) or _("Nothing to process")
        }
        job.finished_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "message",
                "data",
                "finished_at",
            ]
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Download batch job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Download batch failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Download batch failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed download batch %s", job_id)
    finally:
        close_old_connections()


def _run_torrent_batch(job_id: int) -> None:
    """Backward-compatible entry point for torrent-only batch jobs."""
    _run_download_batch(job_id)


def _run_game_download(job_id: int) -> None:
    """Download one direct release and rescan the platform folder."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        from apps.games.models import Game
        from apps.indexers.services import Release

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        data = job.data or {}
        if data.get("mode") == "torrent":
            _run_torrent_download(job_id)
            return
        if data.get("mode") in {"torrent_batch", "download_batch"}:
            _run_download_batch(job_id)
            return
        game = (
            Game.objects.select_related("platform")
            .filter(pk=data.get("game_id"))
            .first()
        )
        if game is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = _("The game no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        release = Release(**data["release"])
        _mark_job_running(
            job,
            _("Downloading %(title)s…") % {"title": release.title},
        )

        tracker.start()
        if release.size:
            tracker.set_total(release.size)
        result = _download_direct_item(
            game, release, progress=tracker, job=job
        )
        tracker.stop()

        imported_names = ", ".join(
            p.name for p in (result.written or result.skipped)[:5]
        )
        job.status = BackgroundJob.Status.SUCCESS
        job.message = _(
            "Downloaded and imported %(files)s into %(platform)s."
        ) % {"files": imported_names, "platform": game.platform.name}
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            _("Download finished: %(game)s") % {"game": game.title},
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
            job.message = _("Download failed: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            if game is not None and not game.files.exists():
                game.status = Game.Status.MISSING
                game.save(update_fields=["status"])
            notify(
                job.user,
                _("Game download failed"),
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
            created_at__gte=_stale_job_cutoff(BackgroundJob.Kind.DOWNLOAD),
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
        message=_("Waiting to download %(game)s…") % {"game": game.title},
        data={"game_id": game.pk, "release": release.as_dict()},
    )
    from apps.games.models import Game

    Game.objects.filter(pk=game.pk).update(status=Game.Status.DOWNLOADING)
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_torrent_download(
    game, release, client, user, *, reuse=False, defer=False
):
    """Queue a torrent that will be prepared with only one selected file.

    ``defer=True`` only creates the queue item. The caller is expected to
    collect several deferred items and hand them to :func:`start_torrent_batch`
    so one platform search does not create a job and a notification per ROM.
    """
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
        release_url=release.url[:2048],
        status=DownloadItem.Status.QUEUED,
        prepared=False,
        size_bytes=release.size or 0,
    )
    Game.objects.filter(pk=game.pk).update(status=Game.Status.DOWNLOADING)
    if defer:
        return None, item

    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.DOWNLOAD,
        platform=game.platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=(
            _("Waiting to reuse torrent for %(game)s…") % {"game": game.title}
            if reuse
            else _("Waiting to prepare torrent for %(game)s…")
            % {"game": game.title}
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
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, item


def start_download_batch(entries, user, platform) -> BackgroundJob:
    """Queue one job for every torrent/direct release of a platform search."""
    entries = list(entries)
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.DOWNLOAD,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=ngettext(
            "Waiting to process %(count)s download…",
            "Waiting to process %(count)s downloads…",
            len(entries),
        ) % {"count": len(entries)},
        data={"mode": "download_batch", "items": entries},
        progress_total=len(entries),
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job


def start_torrent_batch(entries, user, platform) -> BackgroundJob:
    """Backward-compatible alias for torrent-only batch jobs."""
    normalized = [
        {**entry, "mode": entry.get("mode") or "torrent"}
        for entry in entries
    ]
    return start_download_batch(normalized, user, platform)


def _run_indexer_search(job_id: int) -> None:
    """Search every enabled indexer, saving partial results as they arrive."""
    close_old_connections()
    try:
        from apps.games.models import Game
        from apps.indexers.models import Indexer
        from apps.indexers.platforms import platform_match
        from apps.indexers.services import Release, search_indexer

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
            job.message = _("The game no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        indexer_entries = data.get("indexers") or []
        statuses: dict[str, str] = {
            str(entry["id"]): "pending" for entry in indexer_entries
        }
        statuses.update(dict(data.get("statuses") or {}))
        releases = list(data.get("releases") or [])
        release_objects = [
            Release(**release)
            for release in releases
            if isinstance(release, dict)
        ]
        errors = list(data.get("errors") or [])
        pending_entries = [
            entry
            for entry in indexer_entries
            if statuses.get(str(entry["id"])) not in {"done", "empty"}
        ]
        finished = len(indexer_entries) - len(pending_entries)

        def sorted_release_dicts() -> list[dict]:
            """Correct console first, then releases whose console is unknown."""
            def rank(release):
                match = platform_match(game, release)
                return (
                    0 if match > 0 else (1 if match == 0 else 2),
                    release.title.casefold(),
                    release.indexer_name.casefold(),
                )

            return [
                release.as_dict()
                for release in sorted(release_objects, key=rank)
            ]

        data.update(
            {
                "releases": releases,
                "errors": errors,
                "statuses": statuses,
                "current": "",
            }
        )
        job.progress_current = finished
        job.progress_total = len(indexer_entries)
        job.data = data
        _mark_job_running(
            job,
            _("Searching indexers for %(game)s…") % {"game": game.title},
            extra_fields=("progress_current", "progress_total", "data"),
        )

        indexer_map = {
            indexer.pk: indexer
            for indexer in Indexer.objects.filter(
                pk__in=[entry["id"] for entry in indexer_entries],
                enabled=True,
            )
        }

        def search_entry(entry):
            close_old_connections()
            try:
                indexer = indexer_map.get(entry["id"])
                if indexer is None:
                    raise RuntimeError("Indexer is no longer enabled.")
                return entry, search_indexer(indexer, game), None
            except Exception as exc:  # noqa: BLE001 - keep other indexers
                return entry, [], exc
            finally:
                release_connection()

        workers = max(
            1,
            min(
                len(indexer_entries),
                int(getattr(settings, "PRESERVARR_SEARCH_WORKERS", 4)),
            ),
        )
        if pending_entries:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(search_entry, entry): entry
                    for entry in pending_entries
                }
                for future in as_completed(futures):
                    if _job_cancelled(job_id):
                        executor.shutdown(wait=False, cancel_futures=True)
                        return
                    entry, found, error = future.result()
                    name = entry.get("name") or "Indexer"
                    key = str(entry["id"])
                    if error is not None:
                        errors.append(f"{name}: {error}")
                        statuses[key] = "error"
                    elif found:
                        release_objects.extend(found)
                        statuses[key] = "done"
                    else:
                        statuses[key] = "empty"

                    releases = sorted_release_dicts()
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

        if _job_cancelled(job_id):
            return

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
            job.message = _(
                "Automatic search queued the best match for %(game)s: "
                "%(release)s"
            ) % {"game": game.title, "release": auto_selected}
        elif data.get("auto"):
            job.message = _(
                "No suitable release was found for %(game)s."
            ) % {"game": game.title}
        else:
            job.message = ngettext(
                "Found %(count)s release for %(game)s.",
                "Found %(count)s releases for %(game)s.",
                len(releases),
            ) % {"count": len(releases), "game": game.title}
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            _("Indexer search finished: %(game)s") % {"game": game.title},
            job.message,
            level=Notification.Level.SUCCESS,
            url=game.get_absolute_url(),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Indexer search job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Search failed: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Indexer search failed"),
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
            created_at__gte=_stale_job_cutoff(BackgroundJob.Kind.SEARCH),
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
            _("Waiting for automatic search of %(game)s…")
            % {"game": game.title}
            if auto
            else _("Waiting to search indexers for %(game)s…")
            % {"game": game.title}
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
        from apps.dats.index import DatIndex
        from apps.downloadclients.models import DownloadItem
        from apps.games.models import Game
        from apps.games.regions import catalogue_games
        from apps.indexers.auto import choose_best_release, queue_release_download
        from apps.indexers.models import Indexer
        from apps.indexers.services import search_indexer
        from apps.library.parts import game_is_incomplete

        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        platform = job.platform
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = _("The platform no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        candidates = list(
            catalogue_games(platform)
            .filter(
                status__in=[Game.Status.MISSING, Game.Status.OWNED],
                monitored=True,
            )
            .prefetch_related("files__members")
            .order_by("sort_title", "title")
        )
        games = []
        dat_index = None
        for game in candidates:
            if game.status == Game.Status.MISSING:
                games.append(game)
                continue
            files = list(game.files.all())
            if not files:
                continue
            if dat_index is None:
                dat_index = DatIndex.for_platform(platform)
            if game_is_incomplete(
                game, files=files, index=dat_index
            ):
                games.append(game)
        indexers = list(
            Indexer.objects.filter(enabled=True).order_by("priority", "name")
        )
        data = dict(job.data or {})
        done = set(data.get("done_ids") or [])
        target_ids = {game.pk for game in games}
        counts = {
            "grabbed": 0,
            "no_release": 0,
            "queued": 0,
            "error": 0,
            **dict(data.get("counts") or {}),
        }
        batch_entries: list[dict] = list(data.get("batch_entries") or [])
        job.progress_current = len(done & target_ids)
        job.progress_total = len(games)
        data.update(
            {
                "counts": counts,
                "current": "",
                "batch_entries": batch_entries,
                "done_ids": sorted(done),
            }
        )
        job.data = data
        _mark_job_running(
            job,
            _("Searching %(count)s missing games…") % {
                "count": len(games)
            },
            extra_fields=("progress_current", "progress_total", "data"),
        )

        busy_ids = set(
            DownloadItem.objects.filter(game__platform=platform)
            .exclude(status=DownloadItem.Status.FAILED)
            .values_list("game_id", flat=True)
        )
        counts["queued"] += sum(
            1
            for game in games
            if game.pk not in done and game.pk in busy_ids
        )
        done |= busy_ids
        data["done_ids"] = sorted(done)
        job.data = data
        search_games = [
            game
            for game in games
            if game.pk not in done and game.pk not in busy_ids
        ]

        def search_game(candidate):
            close_old_connections()
            found = []
            try:
                for indexer in indexers:
                    try:
                        found.extend(search_indexer(indexer, candidate))
                    except Exception:  # noqa: BLE001 - try next indexer
                        continue
            finally:
                release_connection()
            return found

        workers = max(
            1,
            min(
                len(search_games),
                int(getattr(settings, "PRESERVARR_SEARCH_WORKERS", 4)),
            ),
        )
        if search_games:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(search_game, game): game
                    for game in search_games
                }
                for future in as_completed(futures):
                    if _job_cancelled(job_id):
                        executor.shutdown(wait=False, cancel_futures=True)
                        return
                    game = futures[future]
                    try:
                        releases = future.result()
                    except Exception:  # noqa: BLE001 - count and continue
                        counts["error"] += 1
                        releases = []
                    job.data["current"] = game.title
                    job.message = _("Searching %(game)s…") % {
                        "game": game.title
                    }
                    job.save(update_fields=["data", "message"])

                    best = choose_best_release(game, releases)
                    if best is None:
                        counts["no_release"] += 1
                    else:
                        try:
                            queued, status = queue_release_download(
                                game,
                                best,
                                job.user,
                                defer_torrents=True,
                                defer_directs=True,
                            )
                        except Exception:  # noqa: BLE001 - count and continue
                            counts["error"] += 1
                        else:
                            if status == "direct":
                                counts["grabbed"] += 1
                                Game.objects.filter(pk=game.pk).update(
                                    status=Game.Status.DOWNLOADING
                                )
                                batch_entries.append(
                                    {
                                        "mode": "direct",
                                        "game_id": game.pk,
                                        "release": best.as_dict(),
                                    }
                                )
                            elif status in {"torrent_reuse", "torrent_new"}:
                                counts["grabbed"] += 1
                                if queued is not None:
                                    batch_entries.append(
                                        {
                                            "mode": "torrent",
                                            "item_id": queued.pk,
                                            "release": best.as_dict(),
                                            "reuse": status == "torrent_reuse",
                                        }
                                    )
                            elif status in {
                                "queued",
                                "already",
                                "direct_running",
                            }:
                                counts["queued"] += 1
                            else:
                                counts["error"] += 1

                    job.data["counts"] = counts
                    done.add(game.pk)
                    job.data["done_ids"] = sorted(done)
                    job.data["batch_entries"] = batch_entries
                    job.progress_current = min(
                        job.progress_total, len(done & target_ids)
                    )
                    job.save(
                        update_fields=["data", "progress_current"]
                    )

        if batch_entries and not data.get("batch_started"):
            # One shared job for every release from this platform search.
            data["batch_started"] = True
            job.data = data
            job.save(update_fields=["data"])
            start_download_batch(batch_entries, job.user, platform)

        job.status = BackgroundJob.Status.SUCCESS
        job.message = _(
            "Automatic search finished: %(grabbed)s queued, "
            "%(queued)s already queued, %(missing)s without results, "
            "%(errors)s errors."
        ) % {
            "grabbed": counts["grabbed"],
            "queued": counts["queued"],
            "missing": counts["no_release"],
            "errors": counts["error"],
        }
        job.data["current"] = ""
        job.finished_at = timezone.now()
        job.save(
            update_fields=["status", "message", "data", "finished_at"]
        )
        notify(
            job.user,
            _("Automatic search finished: %(platform)s") % {
                "platform": platform.name
            },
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
            job.message = _("Automatic search failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Automatic search failed"),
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
        message=_("Waiting to search missing games for %(platform)s…")
        % {"platform": platform.name},
        data={"counts": {"grabbed": 0, "no_release": 0, "queued": 0, "error": 0}},
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_library_scan(
    platform,
    user,
    full: bool = False,
    *,
    catalogue_reset_job_id: int | None = None,
) -> tuple[BackgroundJob, bool]:
    """Queue a disk scan for a platform.

    Incremental by default. ``full=True`` re-verifies every indexed file,
    which is useful after changing the platform DAT.
    """
    _expire_stale_jobs(platform, BackgroundJob.Kind.SCAN)
    active = active_job(platform, BackgroundJob.Kind.SCAN)
    if active is not None:
        if catalogue_reset_job_id:
            active_data = dict(active.data or {})
            changed = False
            if active.status == BackgroundJob.Status.QUEUED and full:
                if not active_data.get("full"):
                    active_data["full"] = True
                    changed = True
            if (
                active_data.get("catalogue_reset_job_id")
                != catalogue_reset_job_id
            ):
                active_data["catalogue_reset_job_id"] = (
                    catalogue_reset_job_id
                )
                changed = True
            if changed:
                active.data = active_data
                active.save(update_fields=["data"])
        return active, False

    data = {"full": full}
    if catalogue_reset_job_id:
        data["catalogue_reset_job_id"] = catalogue_reset_job_id
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.SCAN,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=_("Waiting to scan %(platform)s…") % {"platform": platform.name},
        data=data,
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_library_scan_all(user=None) -> list[BackgroundJob]:
    """Queue a scan for every managed platform.

    Used by the scheduler.  Returns only the platforms whose scan was newly
    queued, so an already running scan is not reported twice.
    """
    from apps.platforms.models import Platform

    jobs = []
    platforms = Platform.objects.managed().ordered()
    for platform in platforms:
        job, started = start_library_scan(platform, user)
        if started:
            jobs.append(job)
    return jobs


def _run_dat_sync(job_id: int) -> None:
    """Refresh the DAT catalogue of every managed platform."""
    close_old_connections()
    try:
        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        _mark_job_running(job, _("Updating DAT catalogues…"))

        from apps.dats.sync import DatSyncCancelled, sync_platform_dat
        from apps.platforms.models import Platform

        platforms = list(Platform.objects.managed().ordered())
        data = dict(job.data or {})
        platform_id = data.get("platform_id")
        if platform_id:
            platforms = [
                platform
                for platform in platforms
                if platform.pk == int(platform_id)
            ]
        elif data.get("platform_ids"):
            selected_ids = {int(value) for value in data["platform_ids"]}
            platforms = [
                platform
                for platform in platforms
                if platform.pk in selected_ids
            ]
        force = bool(data.get("force"))
        done = set(data.get("done_ids") or [])
        counts = {
            "updated": 0,
            "unchanged": 0,
            "unsupported": 0,
            "manual": 0,
            "error": 0,
            "games_created": 0,
            "games_removed": 0,
            **dict(data.get("counts") or {}),
        }
        platform_ids = {platform.pk for platform in platforms}
        job.progress_current = len(done & platform_ids)
        job.progress_total = len(platforms)
        job.save(update_fields=["progress_current", "progress_total"])

        def should_cancel():
            return _job_cancelled(job_id)

        for index, platform in enumerate(platforms, 1):
            if _job_cancelled(job_id):
                _log_job_result(job_id)
                _catalogue_reset_dat_finished(job, cancelled=True)
                return
            if platform.pk in done:
                continue
            job.message = _(
                "Updating DATs: %(platform)s (%(current)s/%(total)s)…"
            ) % {
                "platform": platform.name,
                "current": index,
                "total": len(platforms),
            }
            job.progress_current = index
            job.save(update_fields=["message", "progress_current"])
            try:
                if force:
                    result = sync_platform_dat(
                        platform, force=True, should_cancel=should_cancel
                    )
                else:
                    result = sync_platform_dat(
                        platform, should_cancel=should_cancel
                    )
            except DatSyncCancelled:
                _log_job_result(job_id)
                _catalogue_reset_dat_finished(job, cancelled=True)
                return
            status = result.get("status", "error")
            entries = int(result.get("entries") or 0)
            created = int(result.get("games_created") or 0)
            removed = int(result.get("games_removed") or 0)
            if status == "error":
                logger.error(
                    "DAT sync %s failed: %s",
                    platform.name,
                    result.get("error") or "unknown error",
                )
            elif status == "updated":
                logger.info(
                    "DAT sync %s updated: %s entries, %s added, %s removed",
                    platform.name,
                    entries,
                    created,
                    removed,
                )
            elif status == "unchanged":
                logger.info(
                    "DAT sync %s unchanged: %s entries",
                    platform.name,
                    entries,
                )
            else:
                logger.info(
                    "DAT sync %s: %s (%s entries)",
                    platform.name,
                    status,
                    entries,
                )
            counts[status] = counts.get(status, 0) + 1
            counts["games_created"] += int(
                result.get("games_created") or 0
            )
            counts["games_removed"] += int(
                result.get("games_removed") or 0
            )
            report = [
                item
                for item in (data.get("platforms") or [])
                if item.get("id") != platform.pk
            ]
            report.append(
                {
                    "id": platform.pk,
                    "platform": platform.name,
                    "slug": platform.slug,
                    "status": status,
                    "entries": int(result.get("entries") or 0),
                    "games_created": int(
                        result.get("games_created") or 0
                    ),
                    "games_removed": int(
                        result.get("games_removed") or 0
                    ),
                    "error": result.get("error") or "",
                }
            )
            done.add(platform.pk)
            data["done_ids"] = sorted(done)
            data["counts"] = counts
            data["platforms"] = report
            job.data = data
            job.progress_current = min(len(platforms), index)
            job.save(update_fields=["data", "progress_current"])
        if _job_cancelled(job_id):
            _log_job_result(job_id)
            _catalogue_reset_dat_finished(job, cancelled=True)
            return

        job.progress_current = len(platforms)
        job.progress_total = len(platforms)
        data["counts"] = counts
        job.data = data
        if not platforms:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _("No managed platforms to update.")
            level = Notification.Level.INFO
        elif counts["error"]:
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "DAT sync finished with %(errors)s error(s): "
                "%(updated)s updated, %(unchanged)s unchanged."
            ) % {
                "errors": counts["error"],
                "updated": counts["updated"],
                "unchanged": counts["unchanged"],
            }
            level = Notification.Level.WARNING
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _(
                "DAT sync finished: %(updated)s updated, "
                "%(unchanged)s unchanged, %(unsupported)s without source."
            ) % {
                "updated": counts["updated"],
                "unchanged": counts["unchanged"],
                "unsupported": counts["unsupported"],
            }
            level = Notification.Level.SUCCESS
        if counts["games_created"]:
            job.message += " " + ngettext(
                "%(count)s new game added.",
                "%(count)s new games added.",
                counts["games_created"],
            ) % {"count": counts["games_created"]}
        if counts["games_removed"]:
            job.message += " " + ngettext(
                "%(count)s game removed.",
                "%(count)s games removed.",
                counts["games_removed"],
            ) % {"count": counts["games_removed"]}
        report = data.get("platforms") or []
        changed = [
            item
            for item in report
            if item.get("games_created") or item.get("games_removed")
        ]
        if changed:
            details = "; ".join(
                _(
                    "%(platform)s: %(added)s added, %(removed)s removed"
                )
                % {
                    "platform": item["platform"],
                    "added": item["games_created"],
                    "removed": item["games_removed"],
                }
                for item in changed
            )
            job.message += " " + _(
                "Catalogue changes by platform: %(details)s."
            ) % {"details": details}
        failed = [
            item for item in report if item.get("status") == "error"
        ]
        if failed:
            details = "; ".join(
                _("%(platform)s: %(error)s")
                % {
                    "platform": item["platform"],
                    "error": item.get("error") or "—",
                }
                for item in failed
            )
            job.message += " " + _(
                "Errors by platform: %(details)s."
            ) % {"details": details}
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
        _log_job_result(job_id)
        notify(
            job.user,
            _("DAT update finished"),
            job.message,
            level=level,
            url=reverse("platforms:list"),
        )
        _catalogue_reset_dat_finished(job)
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("DAT sync job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("DAT update failed: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            _log_job_result(job_id)
            notify(
                job.user,
                _("DAT update failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
            _catalogue_reset_dat_finished(job)
        except Exception:
            logger.exception("Could not record failed DAT sync %s", job_id)
    finally:
        close_old_connections()


def _run_romm_sync(job_id: int) -> None:
    """Import RomM games and link files that already exist locally."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        from apps.core.models import AppSetting
        from apps.games.romm_sync import sync_romm
        from apps.platforms.models import Platform

        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        _mark_job_running(job, _("Synchronising with RomM…"))

        platforms = list(
            Platform.objects.managed().ordered()
        )
        data = dict(job.data or {})
        platform_id = data.get("platform_id")
        if platform_id:
            platforms = [
                platform
                for platform in platforms
                if platform.pk == int(platform_id)
            ]
        options = dict(data.get("options") or {})
        done = set(data.get("done_ids") or [])
        counts = {
            "platforms": 0,
            "matched": 0,
            "roms": 0,
            "created": 0,
            "updated": 0,
            "files_linked": 0,
            "files_found": 0,
            "links_created": 0,
            "links_updated": 0,
            "skipped": 0,
            "errors": 0,
            **dict(data.get("counts") or {}),
        }

        def checkpoint(platform, platform_result):
            if platform_result.get("matched", True):
                counts["platforms"] += 1
                counts["matched"] += 1
            else:
                counts["skipped"] += 1
            for key in (
                "roms",
                "created",
                "updated",
                "files_linked",
                "files_found",
                "links_created",
                "links_updated",
                "skipped",
            ):
                counts[key] += int(platform_result.get(key) or 0)
            if platform_result.get("error"):
                counts["errors"] += 1
            done.add(platform.pk)
            data["done_ids"] = sorted(done)
            data["counts"] = counts
            job.data = data
            job.save(update_fields=["data"])

        tracker.set_total(len(platforms))
        tracker.advance(len(done))
        tracker.start()
        language = AppSetting.get_solo().metadata_language or "en"
        result = sync_romm(
            platforms,
            language=language,
            progress=tracker,
            skip_ids=set(done),
            on_platform=checkpoint,
            options=options,
        )
        tracker.stop()

        data["counts"] = counts
        data["done_ids"] = sorted(done)
        data["errors"] = result.get("errors") or []
        data["dry_run"] = bool(options.get("dry_run"))
        job.data = data

        if result.get("error") == "not_configured":
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "Set the RomM URL and API key in Settings before syncing."
            )
            level = Notification.Level.WARNING
        elif result.get("error"):
            job.status = BackgroundJob.Status.ERROR
            job.message = _(
                "RomM sync finished with errors: %(errors)s platforms failed."
            ) % {"errors": counts["errors"]}
            level = Notification.Level.WARNING
        else:
            job.status = BackgroundJob.Status.SUCCESS
            if options.get("dry_run"):
                job.message = _(
                    "RomM dry run: %(platforms)s platforms, "
                    "%(created)s games would be created, "
                    "%(files)s files found locally."
                ) % {
                    "platforms": counts["matched"],
                    "created": counts["created"],
                    "files": counts["files_found"],
                }
            else:
                job.message = _(
                    "RomM sync finished: %(platforms)s platforms, "
                    "%(created)s games created, %(updated)s updated, "
                    "%(files)s files linked."
                ) % {
                    "platforms": counts["matched"],
                    "created": counts["created"],
                    "updated": counts["updated"],
                    "files": counts["files_linked"],
                }
            level = Notification.Level.SUCCESS

        job.progress_current = len(platforms)
        job.progress_total = len(platforms)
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
            _("RomM dry run finished")
            if options.get("dry_run")
            else _("RomM sync finished"),
            job.message,
            level=level,
            url=reverse("platforms:list"),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("RomM sync job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("RomM sync failed: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("RomM sync failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed RomM sync %s", job_id)
    finally:
        close_old_connections()


def start_romm_sync(
    user, options: dict | None = None, platform_id: int | None = None
) -> tuple[BackgroundJob, bool]:
    active = active_job(None, BackgroundJob.Kind.ROMM_SYNC)
    if active is not None:
        return active, False
    data = {"options": dict(options or {})}
    if platform_id is not None:
        data["platform_id"] = int(platform_id)
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.ROMM_SYNC,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=_("Waiting to synchronise with RomM…"),
        data=data,
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _run_backup(job_id: int) -> None:
    """Create a full instance backup and prune older automatic archives."""
    close_old_connections()
    try:
        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        _mark_job_running(job, _("Creating a full instance backup…"))

        from apps.core.backups import create_backup, prune_backups
        from apps.core.templatetags.preservarr import human_bytes

        result = create_backup()
        removed = prune_backups()
        job.status = BackgroundJob.Status.SUCCESS
        job.message = _("Backup created: %(name)s (%(size)s).") % {
            "name": result["name"],
            "size": human_bytes(result["size"]),
        }
        if removed:
            job.message += " " + ngettext(
                "%(count)s old backup removed.",
                "%(count)s old backups removed.",
                len(removed),
            ) % {"count": len(removed)}
        job.data = {"backup": result, "removed": removed}
        job.progress_current = 1
        job.progress_total = 1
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
            _("Instance backup finished"),
            job.message,
            level=Notification.Level.SUCCESS,
            url=reverse("core:backups"),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Backup job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Backup failed: %(error)s") % {"error": exc}
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Instance backup failed"),
                job.message,
                level=Notification.Level.ERROR,
                url=reverse("core:backups"),
            )
        except Exception:
            logger.exception("Could not record failed backup job %s", job_id)
    finally:
        close_old_connections()


def _run_health_check(job_id: int) -> None:
    """Run all health checks and store their latest state."""
    close_old_connections()
    try:
        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        _mark_job_running(job, _("Running system health checks…"))
        from apps.core.health import run_health_checks

        outcome = run_health_checks()
        results = outcome.get("results", [])
        warnings = sum(
            1 for result in results if result["status"] == "warning"
        )
        errors = sum(1 for result in results if result["status"] == "error")
        job.status = BackgroundJob.Status.SUCCESS
        job.message = _(
            "Health checks completed: %(warnings)s warning(s), "
            "%(errors)s error(s)."
        ) % {"warnings": warnings, "errors": errors}
        job.data = outcome
        job.progress_current = len(results)
        job.progress_total = len(results)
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
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Health check job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Health checks failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
        except Exception:
            logger.exception("Could not record failed health job %s", job_id)
    finally:
        close_old_connections()


def _run_integrity_scan(job_id: int) -> None:
    """Run or resume a full library integrity scan."""
    close_old_connections()
    tracker = ProgressTracker(job_id)
    try:
        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        scan_id = int((job.data or {}).get("scan_id") or 0)
        from apps.core.models import IntegrityScan
        from apps.library.integrity import run_integrity_scan

        if not scan_id or not IntegrityScan.objects.filter(pk=scan_id).exists():
            job.status = BackgroundJob.Status.ERROR
            job.message = _("The integrity scan no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return
        _mark_job_running(job, _("Verifying library integrity…"))
        tracker.start()
        scan = run_integrity_scan(
            scan_id,
            progress=tracker,
            cancel_check=lambda: _job_cancelled(job_id),
        )
        tracker.stop()
        if scan.status == IntegrityScan.Status.CANCELLED:
            return
        counts = scan.counts or {}
        issues = counts.get("total", 0)
        job.status = (
            BackgroundJob.Status.SUCCESS
            if scan.status == IntegrityScan.Status.COMPLETED
            else BackgroundJob.Status.ERROR
        )
        job.message = _(
            "Integrity scan finished: %(files)s files checked, "
            "%(issues)s issue(s) found."
        ) % {"files": scan.progress_current, "issues": issues}
        job.data = {
            **(job.data or {}),
            "scan_id": scan.pk,
            "counts": counts,
        }
        job.progress_current = scan.progress_current
        job.progress_total = scan.progress_total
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
            _("Library integrity scan finished"),
            job.message,
            level=(
                Notification.Level.WARNING
                if issues
                else Notification.Level.SUCCESS
            ),
            url=reverse("core:integrity"),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Integrity scan job %s failed", job_id)
        try:
            tracker.stop()
        except Exception:
            pass
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Integrity scan failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
        except Exception:
            logger.exception("Could not record failed integrity job %s", job_id)
    finally:
        close_old_connections()


def start_integrity_scan(user) -> tuple[BackgroundJob, bool]:
    """Queue a new integrity scan or resume the unfinished one."""
    active = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.INTEGRITY,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        created_at__gte=_stale_job_cutoff(BackgroundJob.Kind.INTEGRITY),
    ).first()
    if active is not None:
        return active, False
    from apps.core.models import IntegrityScan

    scan = (
        IntegrityScan.objects.filter(
            status__in=[
                IntegrityScan.Status.QUEUED,
                IntegrityScan.Status.RUNNING,
                IntegrityScan.Status.FAILED,
            ],
            updated_at__gte=timezone.now() - timedelta(days=30),
        )
        .order_by("-started_at")
        .first()
    )
    if scan is None:
        scan = IntegrityScan.objects.create()
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.INTEGRITY,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=_("Waiting to verify library integrity…"),
        data={"scan_id": scan.pk},
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_health_check(user) -> tuple[BackgroundJob, bool]:
    """Queue one round of system health checks."""
    active = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.HEALTH,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        created_at__gte=_stale_job_cutoff(BackgroundJob.Kind.HEALTH),
    ).first()
    if active is not None:
        return active, False
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.HEALTH,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=_("Waiting to run system health checks…"),
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_backup(user) -> tuple[BackgroundJob, bool]:
    """Queue a full instance backup."""
    active = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.BACKUP,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        created_at__gte=_stale_job_cutoff(BackgroundJob.Kind.BACKUP),
    ).first()
    if active is not None:
        return active, False
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.BACKUP,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=_("Waiting to create an instance backup…"),
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_dat_sync(
    user,
    platform=None,
    *,
    force: bool = False,
    catalogue_reset_job_id: int | None = None,
    platform_ids=None,
) -> tuple[BackgroundJob, bool]:
    """Queue a DAT refresh for one platform or every managed platform."""
    active = active_job(platform, BackgroundJob.Kind.DAT_SYNC)
    if active is not None:
        return active, False
    data = {}
    if platform is not None:
        data["platform_id"] = platform.pk
    if platform_ids is not None:
        data["platform_ids"] = sorted(
            {int(value) for value in platform_ids}
        )
    if force:
        data["force"] = True
    if catalogue_reset_job_id:
        data["catalogue_reset_job_id"] = catalogue_reset_job_id
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.DAT_SYNC,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=(
            _("Waiting to download the DAT catalogue for %(platform)s…")
            % {"platform": platform.name}
            if platform is not None
            else _("Waiting to update DAT catalogues…")
        ),
        data=data,
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_catalogue_filter(user, platform=None) -> tuple[BackgroundJob, bool]:
    """Queue a 1G1R/version filter rebuild for one or all platforms."""
    active = active_job(platform, BackgroundJob.Kind.CATALOGUE_FILTER)
    if active is not None:
        return active, False
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.CATALOGUE_FILTER,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=(
            _("Waiting to update catalogue filters for %(platform)s…")
            % {"platform": platform.name}
            if platform is not None
            else _("Waiting to update catalogue filters…")
        ),
        data={"platform_id": platform.pk} if platform is not None else {},
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def _run_catalogue_filter(job_id: int) -> None:
    """Reapply 1G1R and version grouping without blocking the web request."""
    close_old_connections()
    try:
        from apps.dats.game_sync import reapply_one_game_one_rom
        from apps.platforms.models import Platform

        job = BackgroundJob.objects.select_related("user", "platform").get(
            pk=job_id
        )
        data = dict(job.data or {})
        platform_id = data.get("platform_id")
        platforms_qs = Platform.objects.managed()
        if platform_id:
            platforms_qs = platforms_qs.filter(pk=platform_id)
        platforms = list(platforms_qs.ordered())
        target_ids = {platform.pk for platform in platforms}
        done = set(data.get("done_ids") or []) & target_ids
        counts = {
            "created": 0,
            "removed": 0,
            "platforms": 0,
            **dict(data.get("counts") or {}),
        }
        job.progress_current = len(done)
        job.progress_total = len(platforms)
        _mark_job_running(
            job,
            _("Updating catalogue filters…"),
            extra_fields=("progress_current", "progress_total"),
        )

        for index, platform in enumerate(platforms, 1):
            if _job_cancelled(job_id):
                return
            if platform.pk in done:
                continue
            job.message = _(
                "Updating catalogue filters: %(platform)s "
                "(%(current)s/%(total)s)…"
            ) % {
                "platform": platform.name,
                "current": index,
                "total": len(platforms),
            }
            job.progress_current = index
            job.save(update_fields=["message", "progress_current"])
            result = reapply_one_game_one_rom(platform)
            counts["created"] += int(result.get("created") or 0)
            counts["removed"] += int(result.get("removed") or 0)
            counts["platforms"] += 1
            done.add(platform.pk)
            data["done_ids"] = sorted(done)
            data["counts"] = counts
            job.data = data
            job.save(update_fields=["data", "progress_current"])

        job.progress_current = len(platforms)
        job.progress_total = len(platforms)
        job.status = BackgroundJob.Status.SUCCESS
        if platforms:
            job.message = _(
                "Catalogue filters updated: %(created)s games created, "
                "%(removed)s removed."
            ) % {
                "created": counts["created"],
                "removed": counts["removed"],
            }
            level = Notification.Level.SUCCESS
        else:
            job.message = _("No managed platforms to update.")
            level = Notification.Level.INFO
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
            _("Catalogue filters updated"),
            job.message,
            level=level,
            url=(
                reverse("platforms:detail", args=[platforms[0].pk])
                if len(platforms) == 1
                else reverse("platforms:list")
            ),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Catalogue filter job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Catalogue filters failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Catalogue filters failed"),
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed catalogue filter")
    finally:
        close_old_connections()


def _active_dat_sync_conflict(platform_ids) -> BackgroundJob | None:
    """Find a queued/running DAT update that overlaps these platforms."""
    target_ids = {int(value) for value in platform_ids}
    active = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.DAT_SYNC,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        created_at__gte=_stale_job_cutoff(BackgroundJob.Kind.DAT_SYNC),
    )
    for job in active:
        data = job.data if isinstance(job.data, dict) else {}
        selected = data.get("platform_ids")
        if selected:
            if not target_ids.intersection(int(value) for value in selected):
                continue
        elif data.get("platform_id"):
            if int(data["platform_id"]) not in target_ids:
                continue
        return job
    return None


def _catalogue_reset_job_for_child(child_job) -> BackgroundJob | None:
    data = child_job.data if isinstance(child_job.data, dict) else {}
    reset_id = data.get("catalogue_reset_job_id")
    if not reset_id:
        return None
    return (
        BackgroundJob.objects.select_related("user")
        .filter(pk=reset_id)
        .first()
    )


def _catalogue_reset_url(reset: BackgroundJob) -> str:
    data = reset.data if isinstance(reset.data, dict) else {}
    platform_id = data.get("platform_id")
    if platform_id:
        return reverse("platforms:detail", args=[platform_id])
    return reverse("platforms:list")


def _abort_catalogue_reset(reset, status: str, message: str) -> None:
    if reset is None or reset.status != BackgroundJob.Status.WAITING:
        return
    reset.status = status
    reset.message = message
    reset.finished_at = timezone.now()
    reset.save(update_fields=["status", "message", "finished_at"])
    _log_job_result(reset.pk)
    cancelled = status == BackgroundJob.Status.CANCELLED
    notify(
        reset.user,
        _("Catalogue reset cancelled")
        if cancelled
        else _("Catalogue reset failed"),
        message,
        level=(
            Notification.Level.WARNING
            if cancelled
            else Notification.Level.ERROR
        ),
        url=_catalogue_reset_url(reset),
    )


def _catalogue_reset_dat_finished(dat_job, *, cancelled: bool = False) -> None:
    """Queue the normal library scan tasks once the DAT phase finishes."""
    reset = _catalogue_reset_job_for_child(dat_job)
    if reset is None or reset.status != BackgroundJob.Status.WAITING:
        return
    data = dict(reset.data or {})
    if data.get("phase") != "dat_sync":
        return
    if cancelled or dat_job.status == BackgroundJob.Status.CANCELLED:
        _abort_catalogue_reset(
            reset,
            BackgroundJob.Status.CANCELLED,
            _("Catalogue reset cancelled because the DAT update was cancelled."),
        )
        return
    report = (dat_job.data or {}).get("platforms") or []
    if dat_job.status == BackgroundJob.Status.ERROR and not report:
        _abort_catalogue_reset(
            reset,
            BackgroundJob.Status.ERROR,
            _(
                "Catalogue reset failed because the DAT update failed: "
                "%(message)s"
            )
            % {"message": dat_job.message},
        )
        return

    from apps.platforms.models import Platform

    target_ids = {int(value) for value in data.get("target_platform_ids") or []}
    platforms = list(Platform.objects.filter(pk__in=target_ids).ordered())
    data["phase"] = "scanning"
    data["scan_done_ids"] = []
    data["scan_job_ids"] = data.get("scan_job_ids") or {}
    data["dat_status"] = dat_job.status
    data["dat_message"] = dat_job.message
    if target_ids:
        data["target_platform_ids"] = sorted(target_ids)
    reset.data = data
    reset.status = BackgroundJob.Status.WAITING
    reset.message = _(
        "Rescanning libraries after catalogue reset (0/%(total)s)…"
    ) % {"total": len(platforms)}
    reset.progress_current = 0
    reset.progress_total = len(platforms)
    reset.save(
        update_fields=[
            "data",
            "status",
            "message",
            "progress_current",
            "progress_total",
        ]
    )
    scan_job_ids = {}
    for platform in platforms:
        scan_job, _started = start_library_scan(
            platform,
            reset.user,
            full=True,
            catalogue_reset_job_id=reset.pk,
        )
        scan_job_ids[str(platform.pk)] = scan_job.pk
    fresh = (
        BackgroundJob.objects.filter(
            pk=reset.pk, status=BackgroundJob.Status.WAITING
        )
        .first()
    )
    if fresh is not None:
        fresh_data = dict(fresh.data or {})
        merged = dict(fresh_data.get("scan_job_ids") or {})
        for key, value in scan_job_ids.items():
            merged.setdefault(key, value)
        fresh_data["scan_job_ids"] = merged
        fresh.data = fresh_data
        fresh.save(update_fields=["data"])
    _worker_wakeup.set()


def _finalize_catalogue_reset(reset_id: int) -> None:
    from apps.games.models import Game
    from apps.platforms.models import Platform

    reset = (
        BackgroundJob.objects.select_related("user")
        .filter(pk=reset_id, status=BackgroundJob.Status.WAITING)
        .first()
    )
    if reset is None:
        return
    data = dict(reset.data or {})
    target_ids = sorted(
        {int(value) for value in data.get("target_platform_ids") or []}
    )
    platforms = list(Platform.objects.filter(pk__in=target_ids).ordered())
    covers = {
        (item["platform_id"], item["title"]): item["cover_path"]
        for item in data.get("covers") or []
    }
    restored = []
    for platform in platforms:
        for game in platform.games.all():
            cover_path = covers.get((platform.pk, game.title))
            if (
                cover_path
                and not game.cover_path
                and (Path(settings.MEDIA_ROOT) / cover_path).exists()
            ):
                game.cover_path = cover_path
                restored.append(game)
    if restored:
        Game.objects.bulk_update(restored, ["cover_path"], batch_size=1000)

    total_games = Game.objects.filter(platform_id__in=target_ids).count()
    target_platform_id = data.get("platform_id")
    target_name = data.get("target_platform_name") or ""
    final_data = {
        "platforms": len(platforms),
        "games": total_games,
        "covers_restored": len(restored),
    }
    if target_platform_id:
        final_data["platform_id"] = target_platform_id
    reset.progress_current = len(platforms)
    reset.progress_total = len(platforms)
    reset.data = final_data
    if not platforms:
        reset.status = BackgroundJob.Status.SUCCESS
        reset.message = _("No managed platforms to reset.")
        level = Notification.Level.INFO
    elif target_platform_id:
        reset.status = BackgroundJob.Status.SUCCESS
        reset.message = _(
            "Catalogue reset finished for %(platform)s: %(games)s games."
        ) % {"platform": target_name, "games": total_games}
        level = Notification.Level.SUCCESS
    else:
        reset.status = BackgroundJob.Status.SUCCESS
        reset.message = _(
            "Catalogue reset finished: %(platforms)s platforms, "
            "%(games)s games."
        ) % {"platforms": len(platforms), "games": total_games}
        level = Notification.Level.SUCCESS
    reset.finished_at = timezone.now()
    reset.save(
        update_fields=[
            "status",
            "message",
            "data",
            "progress_current",
            "progress_total",
            "finished_at",
        ]
    )
    _log_job_result(reset.pk)
    notify(
        reset.user,
        _("Catalogue reset finished"),
        reset.message,
        level=level,
        url=_catalogue_reset_url(reset),
    )


def _catalogue_reset_scan_finished(scan_job, *, cancelled: bool = False) -> None:
    """Advance the reset orchestrator when one queued scan finishes."""
    reset = _catalogue_reset_job_for_child(scan_job)
    if reset is None:
        return
    reset_id = reset.pk
    finalize = False
    cancelled_message = ""
    with transaction.atomic():
        # Only lock the job row itself: joining the nullable user relation
        # makes PostgreSQL reject FOR UPDATE on the outer join.
        reset = (
            BackgroundJob.objects.select_for_update()
            .filter(pk=reset_id, status=BackgroundJob.Status.WAITING)
            .first()
        )
        if reset is None:
            return
        data = dict(reset.data or {})
        if data.get("phase") != "scanning":
            return
        if cancelled or scan_job.status == BackgroundJob.Status.CANCELLED:
            reset.status = BackgroundJob.Status.CANCELLED
            reset.message = _(
                "Catalogue reset cancelled because a library scan was "
                "cancelled."
            )
            reset.finished_at = timezone.now()
            reset.save(
                update_fields=["status", "message", "finished_at"]
            )
            cancelled_message = reset.message
        else:
            target_ids = {
                int(value)
                for value in data.get("target_platform_ids") or []
            }
            done = {int(value) for value in data.get("scan_done_ids") or []}
            if scan_job.platform_id:
                done.add(scan_job.platform_id)
            data["scan_done_ids"] = sorted(done)
            reset.data = data
            remaining = target_ids - done
            if not remaining:
                finalize = True
            else:
                reset.progress_current = len(target_ids & done)
                reset.progress_total = len(target_ids)
                reset.message = _(
                    "Rescanning libraries after catalogue reset "
                    "(%(current)s/%(total)s)…"
                ) % {
                    "current": reset.progress_current,
                    "total": reset.progress_total,
                }
                reset.save(
                    update_fields=[
                        "data",
                        "progress_current",
                        "progress_total",
                        "message",
                    ]
                )
    if cancelled_message:
        _log_job_result(reset.pk)
        notify(
            reset.user,
            _("Catalogue reset cancelled"),
            cancelled_message,
            level=Notification.Level.WARNING,
            url=_catalogue_reset_url(reset),
        )
    elif finalize:
        _finalize_catalogue_reset(reset_id)


def _run_catalogue_reset(job_id: int) -> None:
    """Clear catalogues, then orchestrate the DAT sync and normal scans."""
    close_old_connections()
    try:
        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        _mark_job_running(job, _("Resetting the game catalogue…"))

        from apps.games.models import Game
        from apps.platforms.models import Platform

        target_platform_id = (job.data or {}).get("platform_id")
        if target_platform_id:
            platforms = list(
                Platform.objects.managed()
                .filter(pk=target_platform_id)
                .ordered()
            )
            if not platforms:
                raise ValueError(_("The platform is no longer managed."))
            target_platform = platforms[0]
        else:
            platforms = list(Platform.objects.managed().ordered())
            target_platform = None
        platform_ids = [platform.pk for platform in platforms]
        conflict = _active_dat_sync_conflict(platform_ids)
        if conflict is not None:
            raise ValueError(
                _(
                    "A DAT update is already running. Wait for it to finish "
                    "before resetting the catalogue."
                )
            )
        data = dict(job.data or {})
        if "covers" not in data:
            data["covers"] = [
                {
                    "platform_id": game.platform_id,
                    "title": game.title,
                    "cover_path": game.cover_path,
                }
                for game in Game.objects.filter(
                    platform_id__in=platform_ids
                ).exclude(cover_path="")
            ]
        if not data.get("cleared"):
            Game.objects.filter(platform_id__in=platform_ids).delete()
            data["cleared"] = True
        data["target_platform_ids"] = platform_ids
        if target_platform is not None:
            data["target_platform_name"] = target_platform.name
        job.data = data
        if not platforms:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _("No managed platforms to reset.")
            job.progress_current = 0
            job.progress_total = 0
            job.finished_at = timezone.now()
            job.save(
                update_fields=[
                    "data",
                    "status",
                    "message",
                    "progress_current",
                    "progress_total",
                    "finished_at",
                ]
            )
            notify(
                job.user,
                _("Catalogue reset finished"),
                job.message,
                level=Notification.Level.INFO,
                url=reverse("platforms:list"),
            )
            return

        data.update(
            {
                "phase": "dat_sync",
                "dat_job_id": None,
                "scan_done_ids": [],
                "scan_job_ids": {},
            }
        )
        job.data = data
        job.status = BackgroundJob.Status.WAITING
        job.message = _(
            "Updating DAT catalogues before rescanning libraries…"
        )
        job.progress_current = 0
        job.progress_total = len(platforms)
        job.save(
            update_fields=[
                "data",
                "status",
                "message",
                "progress_current",
                "progress_total",
            ]
        )
        dat_job, started = start_dat_sync(
            job.user,
            target_platform,
            force=True,
            catalogue_reset_job_id=job.pk,
            platform_ids=platform_ids,
        )
        if not started:
            fresh = BackgroundJob.objects.filter(
                pk=job.pk, status=BackgroundJob.Status.WAITING
            ).first()
            if fresh is not None:
                _abort_catalogue_reset(
                    fresh,
                    BackgroundJob.Status.ERROR,
                    _("A DAT update is already running."),
                )
            return
        fresh = BackgroundJob.objects.filter(
            pk=job.pk, status=BackgroundJob.Status.WAITING
        ).first()
        if fresh is not None:
            fresh_data = dict(fresh.data or {})
            fresh_data["dat_job_id"] = dat_job.pk
            fresh.data = fresh_data
            fresh.save(update_fields=["data"])
        _worker_wakeup.set()
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Catalogue reset job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = _("Catalogue reset failed: %(error)s") % {
                "error": exc
            }
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _("Catalogue reset failed"),
                job.message,
                level=Notification.Level.ERROR,
                url=_catalogue_reset_url(job),
            )
        except Exception:
            logger.exception("Could not record failed reset %s", job_id)
    finally:
        close_old_connections()


def _serialize_mame_preview(preview: dict) -> dict:
    keys = (
        "version",
        "layout",
        "current_version",
        "current_layout",
        "current_entries",
        "target_entries",
        "current_machines",
        "target_machines",
        "added_count",
        "removed_count",
        "unchanged_count",
        "library_files",
        "catalogue_games",
        "source_url",
        "date",
        "dat_checksum",
        "cache_path",
        "version_changed",
        "layout_changed",
    )
    data = {key: preview.get(key) for key in keys}
    data["added_preview"] = list(preview.get("added_machines") or [])[:50]
    data["removed_preview"] = list(preview.get("removed_machines") or [])[:50]
    migration = preview.get("migration")
    if isinstance(migration, dict):
        data["migration"] = {
            "legacy": migration.get("legacy"),
            "source_name": migration.get("source_name"),
            "counts": migration.get("counts") or {},
            "matched": [
                {
                    **item,
                    "files": list(item.get("files") or [])[:50],
                }
                for item in list(migration.get("matched") or [])[:50]
            ],
            "unmatched_games": list(
                migration.get("unmatched_games") or []
            )[:30],
            "ambiguous_games": list(
                migration.get("ambiguous_games") or []
            )[:30],
            "unmatched_files": list(
                migration.get("unmatched_files") or []
            )[:30],
        }
    else:
        data["migration"] = None
    return data


def _run_mame_update(job_id: int) -> None:
    """Run a MAME version/layout preview or apply in the background."""
    close_old_connections()
    try:
        from apps.platforms.models import Platform

        job = BackgroundJob.objects.select_related("user").get(pk=job_id)
        data = dict(job.data or {})
        platform = (
            Platform.objects.filter(pk=data.get("platform_id")).first()
        )
        version = str(data.get("version") or "")
        layout = str(data.get("layout") or "")
        apply = bool(data.get("apply"))
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = _("The platform no longer exists.")
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return
        if apply:
            from apps.dats.sync import apply_mame_version

            _mark_job_running(
                job,
                _(
                    "Applying MAME %(version)s (%(layout)s) to "
                    "%(platform)s…"
                )
                % {
                    "version": version,
                    "layout": layout,
                    "platform": platform.name,
                },
                extra_fields=("progress_total",),
            )
            job.progress_total = 2
            job.save(update_fields=["progress_total"])
            result = apply_mame_version(platform, version, layout)
            entries = result.get("entries", 0)
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _(
                "Arcade is now pinned to MAME %(version)s (%(layout)s) "
                "with %(entries)s DAT entries. Existing library files "
                "were not modified or deleted."
            ) % {
                "version": version,
                "layout": layout,
                "entries": entries,
            }
            job.data = {
                **data,
                "entries": entries,
                "version": version,
                "layout": layout,
            }
            job.progress_current = 2
            job.progress_total = 2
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
                _("MAME update finished"),
                job.message,
                level=Notification.Level.SUCCESS,
                url=reverse("platforms:detail", args=[platform.pk])
                + "#mame-catalogue",
            )
            return

        from apps.dats.sync import preview_mame_update

        _mark_job_running(
            job,
            _(
                "Preparing MAME %(version)s (%(layout)s) preview for "
                "%(platform)s…"
            )
            % {
                "version": version,
                "layout": layout,
                "platform": platform.name,
            },
        )
        job.progress_current = 1
        job.progress_total = 2
        job.save(update_fields=["progress_current", "progress_total"])
        preview = preview_mame_update(platform, version, layout)
        serialized = _serialize_mame_preview(preview)
        job.status = BackgroundJob.Status.SUCCESS
        job.message = _(
            "MAME %(version)s (%(layout)s) preview ready: "
            "%(added)s machine(s) added, %(removed)s removed."
        ) % {
            "version": version,
            "layout": layout,
            "added": serialized.get("added_count", 0),
            "removed": serialized.get("removed_count", 0),
        }
        job.data = {
            **data,
            "preview": serialized,
            "version": version,
            "layout": layout,
        }
        job.progress_current = 2
        job.progress_total = 2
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
            _("MAME update preview ready"),
            job.message,
            level=Notification.Level.SUCCESS,
            url=reverse(
                "platforms:mame_preview_job",
                args=[platform.pk, job.pk],
            ),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("MAME update job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            data = dict(job.data or {})
            action = "apply" if data.get("apply") else "prepare"
            job.status = BackgroundJob.Status.ERROR
            job.message = (
                _(
                    "Could not apply the MAME update: %(error)s"
                    if action == "apply"
                    else "Could not prepare the MAME update: %(error)s"
                )
                % {"error": exc}
            )
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                _(
                    "MAME update failed"
                    if action == "apply"
                    else "MAME preview failed"
                ),
                job.message,
                level=Notification.Level.ERROR,
                url=(
                    reverse("platforms:detail", args=[job.platform_id])
                    + "#mame-catalogue"
                    if job.platform_id
                    else ""
                ),
            )
        except Exception:
            logger.exception("Could not record failed MAME job %s", job_id)
    finally:
        close_old_connections()


def start_mame_update(
    platform,
    user,
    version: str,
    layout: str,
    *,
    apply: bool = False,
) -> tuple[BackgroundJob, bool]:
    """Queue a MAME preview or apply operation in the background."""
    from apps.dats.mame_sets import normalize_set_layout
    from apps.dats.mame_source import normalize_mame_version

    version = normalize_mame_version(version)
    layout = normalize_set_layout(layout)
    _expire_stale_jobs(platform, BackgroundJob.Kind.MAME_UPDATE)
    active = active_job(platform, BackgroundJob.Kind.MAME_UPDATE)
    if active is not None:
        return active, False
    message = (
        _("Waiting to apply MAME %(version)s (%(layout)s) to %(platform)s…")
        if apply
        else _(
            "Waiting to prepare MAME %(version)s (%(layout)s) preview "
            "for %(platform)s…"
        )
    ) % {
        "version": version,
        "layout": layout,
        "platform": platform.name,
    }
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.MAME_UPDATE,
        platform=platform,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=message,
        data={
            "platform_id": platform.pk,
            "version": version,
            "layout": layout,
            "apply": bool(apply),
            "mame_source": platform.mame_dat_source,
        },
        progress_total=2,
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True


def start_mame_update_preview(
    platform, user, version: str, layout: str
) -> tuple[BackgroundJob, bool]:
    return start_mame_update(
        platform, user, version, layout, apply=False
    )


def start_mame_update_apply(
    platform, user, version: str, layout: str
) -> tuple[BackgroundJob, bool]:
    return start_mame_update(platform, user, version, layout, apply=True)


def start_catalogue_reset(user, platform=None) -> tuple[BackgroundJob, bool]:
    """Queue a full or single-platform catalogue rebuild from DATs plus a scan."""
    active = active_job(None, BackgroundJob.Kind.CATALOGUE_RESET)
    if active is not None:
        return active, False
    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.CATALOGUE_RESET,
        user=user,
        status=BackgroundJob.Status.QUEUED,
        message=_("Waiting to reset the game catalogue…"),
        data={"platform_id": platform.pk} if platform is not None else {},
    )
    ensure_cover_worker()
    _worker_wakeup.set()
    return job, True
