"""Create a full Preservarr backup from the command line."""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.backups import (
    BackupError,
    backup_directory,
    create_backup,
    prune_backups,
)


class Command(BaseCommand):
    help = (
        "Create a backup archive with the database, covers, DAT files and "
        "clone lists."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            help="Write the archive to this path instead of the backup directory.",
        )
        parser.add_argument(
            "--no-database",
            action="store_true",
            help="Skip the database dump.",
        )
        parser.add_argument(
            "--no-media",
            action="store_true",
            help="Skip cover art.",
        )
        parser.add_argument(
            "--no-dats",
            action="store_true",
            help="Skip DAT files and clone lists.",
        )
        parser.add_argument(
            "--keep",
            type=int,
            default=None,
            help="Override the automatic backup retention count.",
        )

    def handle(self, *args, **options):
        try:
            result = create_backup(
                include_database=not options["no_database"],
                include_media=not options["no_media"],
                include_dats=not options["no_dats"],
            )
        except BackupError as exc:
            raise CommandError(str(exc)) from exc

        source = backup_directory() / result["name"]
        if options["output"]:
            import shutil

            destination = Path(options["output"])
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), destination)
            output = destination
        else:
            output = source

        removed = prune_backups(options["keep"])
        self.stdout.write(
            self.style.SUCCESS(f"Backup written to {output}")
        )
        for name in removed:
            self.stdout.write(f"Removed old backup {name}")
