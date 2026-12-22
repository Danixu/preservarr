"""Copy an existing SQLite database into a PostgreSQL database.

The command uses two live connections: a read-only SQLite connection for the
source and Django's configured PostgreSQL connection as the target. Tables are
copied in foreign-key order inside a single transaction, then derived search
documents are rebuilt and PostgreSQL sequences are advanced to the highest
copied ID.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timezone as dt_timezone
from pathlib import Path
from urllib.parse import quote

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connection, models, transaction
from django.utils import timezone

from apps.core.search import rebuild_search_index

BATCH_SIZE = 1000
SKIP_TABLES = {"django_migrations", "core_searchdocument"}


class DatabaseMigrationError(Exception):
    """The SQLite-to-PostgreSQL migration could not be completed."""


def _sqlite_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _progress(progress, message: str) -> None:
    if progress is not None:
        progress(message)


def _read_sqlite_tables(source: sqlite3.Connection) -> dict[str, list[str]]:
    tables = {}
    rows = source.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    )
    for (name,) in rows:
        info = source.execute(
            f"PRAGMA table_info({_sqlite_identifier(name)})"
        ).fetchall()
        tables[name] = [column[1] for column in info]
    return tables


def _applied_migrations_from_sqlite(
    source: sqlite3.Connection,
) -> set[tuple[str, str]]:
    exists = source.execute(
        "SELECT 1 FROM sqlite_master "
        "WHERE type = 'table' AND name = 'django_migrations'"
    ).fetchone()
    if not exists:
        raise DatabaseMigrationError(
            "The SQLite file is not a Preservarr database "
            "(django_migrations is missing)."
        )
    return {
        (app, name)
        for app, name in source.execute(
            "SELECT app, name FROM django_migrations"
        )
    }


def _applied_migrations_from_target() -> set[tuple[str, str]]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT app, name FROM django_migrations")
        return {(app, name) for app, name in cursor.fetchall()}


def _validate_migration_state(source: sqlite3.Connection) -> None:
    source_migrations = _applied_migrations_from_sqlite(source)
    target_migrations = _applied_migrations_from_target()
    missing = sorted(target_migrations - source_migrations)
    extra = sorted(source_migrations - target_migrations)
    if not missing and not extra:
        return
    details = []
    if missing:
        sample = ", ".join(f"{app}.{name}" for app, name in missing[:5])
        details.append(f"missing {len(missing)} migration(s) in SQLite: {sample}")
    if extra:
        sample = ", ".join(f"{app}.{name}" for app, name in extra[:5])
        details.append(f"SQLite has {len(extra)} unknown migration(s): {sample}")
    raise DatabaseMigrationError(
        "The SQLite database schema does not match this Preservarr version "
        f"({'; '.join(details)}). Back up the SQLite file, run migrations "
        "against it with the SQLite backend, then run this command again."
    )


def _model_field_map() -> tuple[dict[str, models.Model], dict[str, dict[str, object]]]:
    table_models = {}
    field_maps = {}
    for model in apps.get_models(include_auto_created=True):
        if not model._meta.managed or model._meta.proxy:
            continue
        table = model._meta.db_table
        table_models[table] = model
        field_maps[table] = {
            field.column: field
            for field in model._meta.local_concrete_fields
        }
    return table_models, field_maps


def _validate_source_columns(
    source_tables: dict[str, list[str]],
    target_tables: set[str],
    target_columns: dict[str, list[str]],
) -> None:
    missing_tables = sorted(
        table
        for table in target_tables
        if table not in source_tables
    )
    if missing_tables:
        raise DatabaseMigrationError(
            "The SQLite database is missing table(s) required by this "
            f"version: {', '.join(missing_tables[:10])}."
        )
    for table in sorted(target_tables):
        source_columns = set(source_tables[table])
        wanted = set(target_columns[table])
        if source_columns != wanted:
            missing = sorted(wanted - source_columns)
            extra = sorted(source_columns - wanted)
            details = []
            if missing:
                details.append(f"missing columns: {', '.join(missing)}")
            if extra:
                details.append(f"unexpected columns: {', '.join(extra)}")
            raise DatabaseMigrationError(
                f"Schema mismatch in table {table} ({'; '.join(details)}). "
                "Run migrations on the SQLite database first."
            )


def _target_columns(tables: set[str]) -> dict[str, list[str]]:
    columns = {}
    with connection.cursor() as cursor:
        for table in tables:
            description = connection.introspection.get_table_description(
                cursor, table
            )
            columns[table] = [column.name for column in description]
    return columns


def _ordered_tables(tables: set[str]) -> list[str]:
    dependencies = {table: set() for table in tables}
    with connection.cursor() as cursor:
        for table in tables:
            constraints = connection.introspection.get_constraints(
                cursor, table
            )
            for constraint in constraints.values():
                foreign_key = constraint.get("foreign_key")
                if not foreign_key:
                    continue
                referenced = foreign_key[0]
                if referenced in tables and referenced != table:
                    dependencies[table].add(referenced)

    ordered = []
    remaining = set(tables)
    while remaining:
        ready = sorted(
            table
            for table in remaining
            if dependencies[table].isdisjoint(remaining)
        )
        if not ready:
            raise DatabaseMigrationError(
                "Could not determine a foreign-key insertion order for "
                f"tables: {', '.join(sorted(remaining))}."
            )
        for table in ready:
            ordered.append(table)
            remaining.remove(table)
    return ordered


def _convert_value(field, value, table: str, column: str):
    if value is None or field is None:
        return value
    try:
        if isinstance(field, models.JSONField):
            if isinstance(value, str):
                value = json.loads(value, cls=field.decoder)
            return field.get_db_prep_save(value, connection)
        python_value = field.to_python(value)
        if isinstance(field, models.DateTimeField):
            # SQLite stores aware datetimes as UTC without an offset.
            if settings.USE_TZ and timezone.is_naive(python_value):
                python_value = timezone.make_aware(
                    python_value, dt_timezone.utc
                )
        return field.get_db_prep_save(python_value, connection)
    except Exception as exc:
        raise DatabaseMigrationError(
            f"Could not convert {table}.{column} value {value!r} for "
            f"PostgreSQL: {exc}"
        ) from exc


def _copy_table(
    source: sqlite3.Connection,
    table: str,
    columns: list[str],
    fields: dict[str, object],
    progress,
) -> int:
    sqlite_table = _sqlite_identifier(table)
    quoted_columns = ", ".join(_sqlite_identifier(column) for column in columns)
    source_rows = source.execute(
        f"SELECT {quoted_columns} FROM {sqlite_table}"
    )

    target_table = connection.ops.quote_name(table)
    target_columns = ", ".join(
        connection.ops.quote_name(column) for column in columns
    )
    placeholders = ", ".join(["%s"] * len(columns))
    insert_sql = (
        f"INSERT INTO {target_table} ({target_columns}) VALUES ({placeholders})"
    )

    copied = 0
    with connection.cursor() as cursor:
        while True:
            rows = source_rows.fetchmany(BATCH_SIZE)
            if not rows:
                break
            converted = [
                tuple(
                    _convert_value(fields.get(column), value, table, column)
                    for column, value in zip(columns, row)
                )
                for row in rows
            ]
            cursor.executemany(insert_sql, converted)
            copied += len(converted)
    _progress(progress, f"Copied {copied} row(s) from {table}")
    return copied


def _reset_sequences(table_models: dict[str, models.Model]) -> None:
    with connection.cursor() as cursor:
        for table, model in sorted(table_models.items()):
            pk = model._meta.pk
            if pk is None or not pk.column:
                continue
            if pk.get_internal_type() not in {
                "AutoField",
                "BigAutoField",
                "SmallAutoField",
            }:
                continue
            cursor.execute(
                "SELECT pg_get_serial_sequence(%s, %s)",
                [table, pk.column],
            )
            sequence = cursor.fetchone()[0]
            if not sequence:
                continue
            quoted_table = connection.ops.quote_name(table)
            quoted_pk = connection.ops.quote_name(pk.column)
            cursor.execute(f"SELECT MAX({quoted_pk}) FROM {quoted_table}")
            max_id = cursor.fetchone()[0]
            if max_id is None:
                cursor.execute(
                    "SELECT setval(%s, %s, false)", [sequence, 1]
                )
            else:
                cursor.execute(
                    "SELECT setval(%s, %s, true)", [sequence, max_id]
                )


def migrate_sqlite_to_postgres(
    source_path: str | Path,
    *,
    migrate: bool = True,
    progress=None,
) -> dict:
    """Copy ``source_path`` into the configured PostgreSQL database.

    The target tables are replaced in one transaction. Pass ``migrate=False``
    when the PostgreSQL schema has already been migrated to this version.
    """
    if connection.vendor != "postgresql":
        raise DatabaseMigrationError(
            "The target database is not PostgreSQL. Set "
            "PRESERVARR_DATABASE_URL to a postgresql:// URL and try again."
        )

    source_file = Path(source_path).expanduser().resolve()
    if not source_file.is_file():
        raise DatabaseMigrationError(
            f"SQLite database not found: {source_file}"
        )

    if migrate:
        _progress(progress, "Applying migrations to PostgreSQL...")
        call_command("migrate", interactive=False, verbosity=0)

    source_uri = f"file:{quote(str(source_file))}?mode=ro"
    try:
        source = sqlite3.connect(source_uri, uri=True)
    except sqlite3.Error as exc:
        raise DatabaseMigrationError(
            f"Could not open the SQLite database {source_file}: {exc}"
        ) from exc
    try:
        source_tables = _read_sqlite_tables(source)
        with connection.cursor() as cursor:
            all_target_tables = set(connection.introspection.table_names(cursor))

        if "django_migrations" not in all_target_tables:
            raise DatabaseMigrationError(
                "The PostgreSQL database has no django_migrations table. "
                "Run migrations on it first."
            )
        _validate_migration_state(source)

        copy_tables = all_target_tables - SKIP_TABLES
        target_columns = _target_columns(copy_tables)
        _validate_source_columns(source_tables, copy_tables, target_columns)

        table_models, field_maps = _model_field_map()
        ordered_tables = _ordered_tables(copy_tables)

        stats = {"tables": {}, "rows": 0, "search_documents": 0}
        with transaction.atomic():
            truncate_tables = ",\n    ".join(
                connection.ops.quote_name(table)
                for table in sorted(all_target_tables - {"django_migrations"})
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    f"TRUNCATE TABLE {truncate_tables} RESTART IDENTITY CASCADE"
                )
            _progress(
                progress,
                f"Replaced PostgreSQL tables and copying {len(ordered_tables)} "
                "table(s)...",
            )
            for table in ordered_tables:
                copied = _copy_table(
                    source,
                    table,
                    target_columns[table],
                    field_maps.get(table, {}),
                    progress,
                )
                stats["tables"][table] = copied
                stats["rows"] += copied

            _progress(progress, "Rebuilding search index...")
            stats["search_documents"] = rebuild_search_index()
            _reset_sequences(table_models)
        return stats
    except sqlite3.DatabaseError as exc:
        raise DatabaseMigrationError(
            f"Could not read the SQLite database {source_file}: {exc}"
        ) from exc
    finally:
        source.close()
