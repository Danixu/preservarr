import os
import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.downloadclients.sync import sync_all


def _default_interval() -> float:
    try:
        return float(os.environ.get("PRESERVARR_DOWNLOAD_SYNC_INTERVAL", "5"))
    except (TypeError, ValueError):
        return 5.0


class Command(BaseCommand):
    help = "Poll qBittorrent and import completed downloads into the library."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop",
            action="store_true",
            help="Keep running and synchronise at a fixed interval.",
        )
        parser.add_argument(
            "--interval",
            type=float,
            default=_default_interval(),
            help="Seconds between synchronisations in --loop mode.",
        )

    def handle(self, *args, **options):
        if not options["loop"]:
            self._sync_once()
            return

        interval = max(1.0, float(options["interval"]))
        stop = threading.Event()

        def request_stop(signum, frame):
            stop.set()

        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)

        while not stop.is_set():
            try:
                close_old_connections()
                self._sync_once()
            except Exception as exc:  # pragma: no cover - defensive worker
                self.stderr.write(f"Download sync failed: {exc}")
            finally:
                close_old_connections()
            stop.wait(interval)

    def _sync_once(self):
        result = sync_all()
        errors = result.get("errors", [])
        changed = any(
            result.get(key) for key in ("updated", "imported", "failed")
        )
        # In production this command runs every few seconds, so stay quiet
        # unless something actually happened. Debug mode keeps the full
        # summary to make local testing easier.
        if settings.DEBUG or changed or errors:
            self.stdout.write(
                f"Tracked {result['tracked']} items: "
                f"{result['updated']} updated, "
                f"{result['imported']} imported, "
                f"{result['failed']} failed."
            )
        for error in errors:
            self.stderr.write(error)
