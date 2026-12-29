"""Poll a configured watch folder and queue imports for new files."""

from __future__ import annotations

import fcntl
import logging
import os
import sys
import threading
import time
from pathlib import Path

from django.conf import settings

from apps.core.db import close_old_connections, release_connection
from apps.core.models import AppSetting, BackgroundJob

logger = logging.getLogger(__name__)

_thread: threading.Thread | None = None
_thread_lock = threading.Lock()


def _has_incoming_files(root: Path, processed_name: str) -> bool:
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            name
            for name in dirnames
            if name != processed_name and not name.startswith(".")
        ]
        for filename in filenames:
            if filename.startswith("."):
                continue
            return True
    return False


def _try_lock():
    path = Path(settings.DATA_DIR) / "watch_worker.lock"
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


def scan_watch_folders() -> int:
    """Queue one import when the configured watch folder has files."""
    app_setting = AppSetting.get_solo()
    if not app_setting.watch_folder_enabled:
        return 0
    path = (app_setting.watch_folder_path or "").strip()
    if not path:
        return 0
    root = Path(path)
    if not root.is_dir():
        return 0
    active = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.IMPORT,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        data__watch_folder=True,
    ).exists()
    if active:
        return 0
    processed_name = app_setting.watch_folder_processed or "_processed"
    if not _has_incoming_files(root, processed_name):
        return 0
    from apps.core.tasks import start_folder_import

    start_folder_import(
        str(root),
        None,
        mode=app_setting.watch_folder_mode or "copy",
        watch=True,
    )
    return 1


def _loop() -> None:
    interval = max(10, int(getattr(settings, "PRESERVARR_WATCH_INTERVAL", 60)))
    while True:
        descriptor = _try_lock()
        if descriptor is None:
            time.sleep(interval)
            continue
        try:
            close_old_connections()
            scan_watch_folders()
        except Exception:  # pragma: no cover - keep the watcher alive
            logger.exception("Watch folder check failed")
        finally:
            release_connection()
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)
        time.sleep(interval)


def ensure_watch_worker() -> bool:
    """Start the watch-folder poller once per process."""
    global _thread
    if "test" in sys.argv:
        return False
    if os.environ.get("PRESERVARR_WATCHER", "true").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return False
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return False
        _thread = threading.Thread(
            target=_loop,
            name="preservarr-watch-folder",
            daemon=True,
        )
        _thread.start()
        return True
