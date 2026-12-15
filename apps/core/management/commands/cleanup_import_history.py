"""Remove expired import history entries from the database."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.import_history import import_history_cutoff, prune_import_history
from apps.core.models import ImportItem


class Command(BaseCommand):
    help = "Delete import history entries older than the configured retention."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="Override PRESERVARR_IMPORT_HISTORY_DAYS for this run.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Count expired entries without deleting them.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        cutoff = import_history_cutoff(days=days)
        if cutoff is None:
            self.stdout.write("Import history retention is disabled.")
            return
        if options["dry_run"]:
            count = ImportItem.objects.filter(created_at__lt=cutoff).count()
            self.stdout.write(
                f"Would remove {count} expired import history "
                f"{'entry' if count == 1 else 'entries'}."
            )
            return
        removed = prune_import_history(days=days)
        self.stdout.write(
            f"Removed {removed} expired import history "
            f"{'entry' if removed == 1 else 'entries'}."
        )
