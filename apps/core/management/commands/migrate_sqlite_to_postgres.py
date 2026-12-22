"""Migrate an existing SQLite Preservarr database into PostgreSQL."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.core.database_migration import (
    DatabaseMigrationError,
    migrate_sqlite_to_postgres,
)


class Command(BaseCommand):
    help = (
        "Copy the existing SQLite database into the configured PostgreSQL "
        "database. Set PRESERVARR_DATABASE_URL to the PostgreSQL URL first."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            help=(
                "Path to the SQLite database. Defaults to PRESERVARR_DB_PATH "
                "or DATA_DIR/db.sqlite3."
            ),
        )
        parser.add_argument(
            "--skip-migrate",
            action="store_true",
            help="Do not run PostgreSQL migrations before copying data.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Replace the PostgreSQL database contents without asking.",
        )

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError(
                "The target database is not PostgreSQL. Set "
                "PRESERVARR_DATABASE_URL to a postgresql:// URL first."
            )

        source = (
            options["source"]
            or os.environ.get("PRESERVARR_DB_PATH")
            or str(Path(settings.DATA_DIR) / "db.sqlite3")
        )
        source_path = Path(source).expanduser()
        if not source_path.is_file():
            raise CommandError(f"SQLite database not found: {source_path}")

        if not options["force"]:
            if not sys.stdin.isatty():
                raise CommandError(
                    "Refusing to replace PostgreSQL data without confirmation. "
                    "Pass --force to continue."
                )
            self.stdout.write(
                self.style.WARNING(
                    "This will replace ALL data in the PostgreSQL database "
                    f"with data from {source_path}."
                )
            )
            answer = input("Continue? [y/N] ")
            if answer.strip().lower() not in {"y", "yes"}:
                raise CommandError("Migration cancelled.")

        try:
            result = migrate_sqlite_to_postgres(
                source_path,
                migrate=not options["skip_migrate"],
                progress=self.stdout.write,
            )
        except DatabaseMigrationError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Migrated {result['rows']} row(s) from {source_path} to "
                f"PostgreSQL and rebuilt {result['search_documents']} "
                "search document(s)."
            )
        )
