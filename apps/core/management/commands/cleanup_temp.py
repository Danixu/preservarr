"""Remove stale temporary directories left by interrupted imports or jobs."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

TEMP_PREFIXES = (
    "tmp",
    "preservarr-import-",
    "preservarr-dat-",
    "preservarr-backup-",
    "preservarr-restore-",
    "preservarr-validate-",
    "preservarr-static-",
)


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
            bases = [Path(options["path"])]
        else:
            bases = [
                Path(settings.DATA_DIR),
                Path(settings.PRESERVARR_BACKUP_DIR),
            ]

        resolved_bases = []
        for base in bases:
            base = base.expanduser()
            if not base.is_dir():
                if options["path"]:
                    raise CommandError(f"Not a directory: {base}")
                continue
            try:
                resolved = base.resolve(strict=True)
            except OSError as exc:
                raise CommandError(f"Cannot resolve {base}: {exc}") from exc
            if resolved not in resolved_bases:
                resolved_bases.append(resolved)

        if not resolved_bases:
            raise CommandError("No directory to inspect.")

        cutoff = time.time() - max(0.0, options["older_than"]) * 3600
        candidates = []
        for base in resolved_bases:
            for path in base.iterdir():
                if not path.is_dir() or path.is_symlink():
                    continue
                if not path.name.startswith(TEMP_PREFIXES):
                    continue
                try:
                    if path.stat().st_mtime > cutoff:
                        continue
                except OSError:
                    continue
                candidates.append(path)

        if not candidates:
            self.stdout.write("No stale temporary directories found.")
            return

        for path in candidates:
            if options["dry_run"]:
                self.stdout.write(f"Would remove {path}")
                continue
            try:
                shutil.rmtree(path)
            except OSError as exc:
                self.stderr.write(
                    self.style.WARNING(f"Could not remove {path}: {exc}")
                )
            else:
                self.stdout.write(f"Removed {path}")
