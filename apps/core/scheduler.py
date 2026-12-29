"""Small in-process scheduler for periodic maintenance tasks.

The scheduler does not run the work itself: it enqueues the same
``BackgroundJob`` records used by the web UI, so scans and DAT updates keep
their progress, cancellation and notification behaviour.  A file lock makes
sure only one process checks the schedule at a time, which is enough for a
couple of Gunicorn workers without adding Celery or Redis.
"""

from __future__ import annotations

import fcntl
import logging
import os
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import OperationalError, ProgrammingError
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.db import close_old_connections, release_connection
from apps.core.models import BackgroundJob, ScheduledTask

logger = logging.getLogger(__name__)

TICK_SECONDS = 30
FIRST_DELAY_SECONDS = 10
FIRST_RUN_MINUTES = 5
STAGGER_MINUTES = 15
MAX_INTERVAL_HOURS = 24 * 30
ANALYZE_RETRY_MINUTES = 15
ACTIVE_JOB_HOURS = 6

_start_lock = threading.Lock()
_thread: threading.Thread | None = None

# Management commands that must not start a scheduler thread.  The thread is a
# daemon, but avoiding it keeps commands deterministic and lets ``test`` use
# the in-memory database without a background connection.
_SKIP_COMMANDS = {
    "test",
    "migrate",
    "makemigrations",
    "collectstatic",
    "shell",
    "dbshell",
    "createsuperuser",
    "changepassword",
    "check",
    "loaddata",
    "dumpdata",
    "makemessages",
    "compilemessages",
    "seed_demo",
    "create_api_key",
    "import_dat",
    "sync_dats",
    "scan_library",
    "sync_downloads",
    "update_covers",
    "update_metadata",
    "localize_covers",
    "optimize_covers",
    "apply_one_game_one_rom",
    "rebuild_search_index",
    "check_dat_sources",
    "backup",
    "check_health",
    "snapshot_metrics",
    "integrity_scan",
}


def _database_is_sqlite() -> bool:
    engine = (
        settings.DATABASES.get("default", {}).get("ENGINE", "")
    )
    return engine.endswith("sqlite3")


def run_sqlite_analyze() -> bool:
    """Refresh SQLite planner statistics; return False on other backends."""
    from django.db import connection

    if connection.vendor != "sqlite":
        return False
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE")
    return True


def _has_active_jobs(now) -> bool:
    cutoff = now - timedelta(hours=ACTIVE_JOB_HOURS)
    return BackgroundJob.objects.filter(
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
            BackgroundJob.Status.WAITING,
        ],
        created_at__gte=cutoff,
    ).exists()


def _task_defaults() -> list[tuple[str, bool, int]]:
    return [
        (
            ScheduledTask.Kind.DAT_SYNC,
            bool(getattr(settings, "PRESERVARR_DAT_SYNC", True)),
            max(
                1,
                int(
                    getattr(
                        settings, "PRESERVARR_DAT_SYNC_INTERVAL_HOURS", 24
                    )
                ),
            ),
        ),
        (
            ScheduledTask.Kind.LIBRARY_SCAN,
            bool(getattr(settings, "PRESERVARR_LIBRARY_SCAN", True)),
            max(
                1,
                int(
                    getattr(
                        settings, "PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS", 24
                    )
                ),
            ),
        ),
        (
            ScheduledTask.Kind.BACKUP,
            bool(getattr(settings, "PRESERVARR_BACKUP_SCHEDULE", True)),
            max(
                1,
                int(getattr(settings, "PRESERVARR_BACKUP_INTERVAL_HOURS", 24)),
            ),
        ),
        (
            ScheduledTask.Kind.HEALTH,
            bool(getattr(settings, "PRESERVARR_HEALTH_SCHEDULE", True)),
            max(
                1,
                int(getattr(settings, "PRESERVARR_HEALTH_INTERVAL_HOURS", 1)),
            ),
        ),
        (
            ScheduledTask.Kind.METRICS,
            bool(getattr(settings, "PRESERVARR_METRICS_SNAPSHOT", True)),
            max(
                1,
                int(getattr(settings, "PRESERVARR_METRICS_INTERVAL_HOURS", 24)),
            ),
        ),
        (
            ScheduledTask.Kind.SQLITE_ANALYZE,
            bool(getattr(settings, "PRESERVARR_SQLITE_ANALYZE", True))
            and _database_is_sqlite(),
            max(
                1,
                int(
                    getattr(
                        settings,
                        "PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS",
                        168,
                    )
                ),
            ),
        ),
        (
            ScheduledTask.Kind.IMPORT_HISTORY_CLEANUP,
            True,
            24,
        ),
        (
            ScheduledTask.Kind.TEMP_CLEANUP,
            bool(getattr(settings, "PRESERVARR_TEMP_CLEANUP", True)),
            24,
        ),
        (
            ScheduledTask.Kind.DOWNLOAD_HISTORY_CLEANUP,
            bool(
                getattr(
                    settings, "PRESERVARR_DOWNLOAD_HISTORY_CLEANUP", True
                )
            ),
            24,
        ),
        (
            ScheduledTask.Kind.INTEGRITY,
            bool(getattr(settings, "PRESERVARR_INTEGRITY_SCHEDULE", False)),
            max(
                24,
                int(
                    getattr(
                        settings, "PRESERVARR_INTEGRITY_INTERVAL_HOURS", 720
                    )
                ),
            ),
        ),
    ]


def ensure_default_tasks(now=None) -> list[ScheduledTask]:
    """Create the known tasks and give new ones a staggered first run."""
    now = now or timezone.now()
    tasks = []
    for index, (kind, enabled, interval) in enumerate(_task_defaults()):
        # A full integrity pass can take hours, so its first automatic run is
        # one whole interval away instead of starting shortly after startup.
        if kind == ScheduledTask.Kind.INTEGRITY:
            first_run = now + timedelta(hours=interval)
        else:
            first_run = now + timedelta(
                minutes=FIRST_RUN_MINUTES + index * STAGGER_MINUTES
            )
        task, created = ScheduledTask.objects.get_or_create(
            kind=kind,
            defaults={
                "enabled": enabled,
                "interval_hours": interval,
                "next_run_at": first_run if enabled else None,
            },
        )
        if not created and task.enabled and task.next_run_at is None:
            task.next_run_at = first_run
            task.save(update_fields=["next_run_at"])
        tasks.append(task)
    return tasks


def reschedule_task(task: ScheduledTask, now=None) -> None:
    """Recompute the next run after the user changes its schedule."""
    now = now or timezone.now()
    if not task.enabled:
        task.next_run_at = None
    else:
        base = task.last_run_at or now
        next_run = base + timedelta(hours=task.interval_hours)
        if next_run <= now:
            next_run = now + timedelta(minutes=FIRST_RUN_MINUTES)
        task.next_run_at = next_run
    task.save(
        update_fields=[
            "enabled",
            "interval_hours",
            "next_run_at",
            "updated_at",
        ]
    )


def _dispatch(task: ScheduledTask) -> str:
    """Queue the job behind ``task`` and return a short status message."""
    from apps.core.tasks import (
        start_backup,
        start_dat_sync,
        start_health_check,
        start_integrity_scan,
        start_library_scan_all,
    )

    if task.kind == ScheduledTask.Kind.SQLITE_ANALYZE:
        if not _database_is_sqlite():
            return _("Only available for SQLite.")
        if not run_sqlite_analyze():
            return _("Only available for SQLite.")
        return _("SQLite ANALYZE completed.")

    if task.kind == ScheduledTask.Kind.INTEGRITY:
        _job, started = start_integrity_scan(None)
        if started:
            return _("Library integrity scan queued.")
        return _("An integrity scan was already queued or running.")

    if task.kind == ScheduledTask.Kind.IMPORT_HISTORY_CLEANUP:
        from apps.core.import_history import prune_import_history

        removed = prune_import_history()
        return ngettext(
            "Removed %(count)s expired import history entry.",
            "Removed %(count)s expired import history entries.",
            removed,
        ) % {"count": removed}

    if task.kind == ScheduledTask.Kind.TEMP_CLEANUP:
        from apps.core.temp_cleanup import (
            active_import_jobs,
            cleanup_temp_directories,
        )

        if active_import_jobs().exists():
            return _("Deferred: import jobs are still running.")
        removed, errors = cleanup_temp_directories(
            remove_imports_regardless_age=True
        )
        message = ngettext(
            "Removed %(count)s temporary directory.",
            "Removed %(count)s temporary directories.",
            len(removed),
        ) % {"count": len(removed)}
        if errors:
            message = f"{message} " + ngettext(
                "%(count)s could not be removed.",
                "%(count)s could not be removed.",
                len(errors),
            ) % {"count": len(errors)}
        return message

    if task.kind == ScheduledTask.Kind.DOWNLOAD_HISTORY_CLEANUP:
        from apps.downloadclients.cleanup import prune_download_history

        removed = prune_download_history()
        return ngettext(
            "Removed %(count)s expired download queue item.",
            "Removed %(count)s expired download queue items.",
            removed,
        ) % {"count": removed}

    if task.kind == ScheduledTask.Kind.METRICS:
        from apps.core.snapshots import record_snapshot

        snapshot = record_snapshot()
        return _("Metrics snapshot saved for %(date)s.") % {
            "date": snapshot.date
        }

    if task.kind == ScheduledTask.Kind.HEALTH:
        _job, started = start_health_check(None)
        if started:
            return _("Health checks queued.")
        return _("Health checks were already queued or running.")

    if task.kind == ScheduledTask.Kind.BACKUP:
        _job, started = start_backup(None)
        if started:
            return _("Instance backup queued.")
        return _("A backup was already queued or running.")

    if task.kind == ScheduledTask.Kind.DAT_SYNC:
        _job, started = start_dat_sync(None)
        if started:
            return _("DAT update queued.")
        return _("A DAT update was already active.")

    if task.kind == ScheduledTask.Kind.LIBRARY_SCAN:
        jobs = start_library_scan_all(None)
        if jobs:
            return ngettext(
                "%(count)s library scan queued.",
                "%(count)s library scans queued.",
                len(jobs),
            ) % {"count": len(jobs)}
        return _("There are no managed platforms to scan.")

    return _("Unknown scheduled task.")


def run_due_tasks(now=None) -> int:
    """Queue every enabled task whose next run is due.

    Returns the number of tasks that were processed (queued or failed).
    """
    now = now or timezone.now()
    ensure_default_tasks(now)
    due = list(
        ScheduledTask.objects.filter(enabled=True, next_run_at__lte=now)
        .order_by("next_run_at", "pk")
    )
    # Queue other maintenance jobs first so the SQLite maintenance task can
    # see whether the queue is still busy and defer itself.
    ordered = [
        task for task in due if task.kind != ScheduledTask.Kind.SQLITE_ANALYZE
    ] + [
        task for task in due if task.kind == ScheduledTask.Kind.SQLITE_ANALYZE
    ]
    processed = 0
    for task in ordered:
        if task.kind == ScheduledTask.Kind.SQLITE_ANALYZE and _has_active_jobs(
            now
        ):
            task.last_message = _(
                "Deferred: background tasks are still running."
            )
            task.next_run_at = now + timedelta(minutes=ANALYZE_RETRY_MINUTES)
            task.save(
                update_fields=["last_message", "next_run_at", "updated_at"]
            )
            continue
        if task.kind == ScheduledTask.Kind.TEMP_CLEANUP:
            from apps.core.temp_cleanup import active_import_jobs

            if active_import_jobs(now).exists():
                task.last_message = _(
                    "Deferred: import jobs are still running."
                )
                task.next_run_at = now + timedelta(
                    minutes=ANALYZE_RETRY_MINUTES
                )
                task.save(
                    update_fields=[
                        "last_message",
                        "next_run_at",
                        "updated_at",
                    ]
                )
                continue
        try:
            message = _dispatch(task)
            task.last_status = ScheduledTask.Status.SUCCESS
        except Exception as exc:  # pragma: no cover - defensive guard
            logger.exception("Scheduled task %s failed", task.kind)
            message = str(exc)
            task.last_status = ScheduledTask.Status.ERROR
        task.last_message = message
        task.last_run_at = now
        task.schedule_next(now)
        task.save(
            update_fields=[
                "last_message",
                "last_status",
                "last_run_at",
                "next_run_at",
                "updated_at",
            ]
        )
        processed += 1
    return processed


def _lock_path() -> Path:
    return Path(settings.DATA_DIR) / "scheduler.lock"


def _try_lock():
    try:
        descriptor = os.open(
            _lock_path(), os.O_CREAT | os.O_RDWR, 0o644
        )
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def _unlock(descriptor) -> None:
    try:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _loop() -> None:
    time.sleep(FIRST_DELAY_SECONDS)
    while True:
        descriptor = _try_lock()
        if descriptor is not None:
            try:
                close_old_connections()
                run_due_tasks()
            except (OperationalError, ProgrammingError):
                logger.debug("Scheduler waiting for the database to be ready")
            except Exception:  # pragma: no cover - keep the scheduler alive
                logger.exception("Scheduler iteration failed")
            finally:
                release_connection()
                _unlock(descriptor)
        time.sleep(TICK_SECONDS)


def start_scheduler() -> bool:
    """Start the scheduler thread once for this process."""
    global _thread
    with _start_lock:
        if _thread is not None and _thread.is_alive():
            return False
        _thread = threading.Thread(
            target=_loop,
            name="preservarr-scheduler",
            daemon=True,
        )
        _thread.start()
        return True


def maybe_start_scheduler() -> bool:
    """Start the scheduler from ``AppConfig.ready`` when it makes sense."""
    disabled = os.environ.get("PRESERVARR_SCHEDULER", "true")
    if disabled.strip().lower() in {"0", "false", "no", "off"}:
        return False

    args = sys.argv[1:]
    if "runserver" in args:
        # The autoreloader runs Django twice; only the serving child should
        # own a background thread.
        if (
            "--noreload" not in args
            and os.environ.get("RUN_MAIN") != "true"
        ):
            return False
    elif any(arg in _SKIP_COMMANDS for arg in args):
        return False
    return start_scheduler()
