"""Store the daily metric snapshot from the command line."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.snapshots import record_snapshot


class Command(BaseCommand):
    help = "Record one aggregate metric snapshot for the current day."

    def handle(self, *args, **options):
        snapshot = record_snapshot()
        self.stdout.write(
            self.style.SUCCESS(
                f"Metrics snapshot saved for {snapshot.date}: "
                f"{snapshot.file_count} files, "
                f"{snapshot.library_bytes} bytes, "
                f"{snapshot.game_total} games."
            )
        )
