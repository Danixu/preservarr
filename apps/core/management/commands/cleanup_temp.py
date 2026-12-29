"""Remove stale temporary directories left by interrupted imports or jobs."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.temp_cleanup import cleanup_temp_directories


class Command(BaseCommand):
    help = (
        "Delete stale temporary directories created by imports, DAT imports, "
        "backups or restores."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--path",
            default=None,
            help=(
                "Directory to inspect. Defaults to PRESERVARR_DATA_DIR and "
                "the configured backup directory."
            ),
        )
        parser.add_argument(
            "--older-than",
            type=float,
            default=24,
            metavar="HOURS",
            help="Only delete directories older than this many hours (24).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List matching directories without deleting them.",
        )

    def handle(self, *args, **options):
        if options["path"]:
            base = Path(options["path"]).expanduser()
            if not base.is_dir():
                raise CommandError(f"Not a directory: {base}")
            bases = [base]
        else:
            bases = [
                Path(settings.DATA_DIR),
                Path(settings.PRESERVARR_BACKUP_DIR),
            ]

        existing = [base for base in bases if base.is_dir()]
        if not existing:
            raise CommandError("No directory to inspect.")

        removed, errors = cleanup_temp_directories(
            bases=existing,
            older_than_hours=options["older_than"],
            dry_run=options["dry_run"],
        )
        if not removed and not errors:
            self.stdout.write("No stale temporary directories found.")
            return
        for path in removed:
            if options["dry_run"]:
                self.stdout.write(f"Would remove {path}")
            else:
                self.stdout.write(f"Removed {path}")
        for path, error in errors:
            self.stderr.write(
                self.style.WARNING(f"Could not remove {path}: {error}")
            )
