"""Create, inspect and restore full Preservarr backups.

The database is exported in the native format of the configured engine so a
SQLite installation never has to load PostgreSQL tools (and vice versa):

* SQLite uses the online backup API and stores a complete ``.sqlite3`` file.
* PostgreSQL uses ``pg_dump --format=custom`` and is restored with
  ``pg_restore``.

Media (covers), DAT files and clone lists are added to the same gzip tarball.
Configuration lives in the database, and a readable JSON snapshot is included
for diagnostics and manual recovery.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from datetime import datetime
from datetime import timezone as dt_timezone
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.db import connection, connections
from django.utils import timezone

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
BACKUP_PREFIX = "preservarr-backup-"
PRE_RESTORE_PREFIX = "preservarr-pre-restore-"
MANIFEST_NAME = "manifest.json"
CONFIG_NAME = "config/settings.json"
DATABASE_DIR = "database"
MEDIA_DIR = "files/media"
DATS_DIR = "files/dats"


class BackupError(Exception):
    """A backup could not be created, validated or restored."""


def backup_directory() -> Path:
    directory = Path(settings.PRESERVARR_BACKUP_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _engine() -> str:
    return connection.vendor


def _database_name() -> str:
    return str(settings.DATABASES["default"]["NAME"])


def _timestamp() -> str:
    return timezone.now().strftime("%Y%m%d-%H%M%S")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_stats(root: Path) -> dict:
    files = 0
    size = 0
    if root.exists():
        for directory, _dirnames, filenames in os.walk(root):
            for filename in filenames:
                path = Path(directory) / filename
                if path.is_symlink() or not path.is_file():
                    continue
                files += 1
                try:
                    size += path.stat().st_size
                except OSError:
                    continue
    return {"included": root.exists(), "files": files, "bytes": size}


def _add_tree(archive: tarfile.TarFile, root: Path, arcname: str) -> None:
    if not root.exists():
        return
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            name
            for name in dirnames
            if not (Path(directory) / name).is_symlink()
        ]
        relative = Path(directory).relative_to(root)
        archive.add(
            directory,
            arcname=str(Path(arcname) / relative),
            recursive=False,
        )
        for filename in filenames:
            path = Path(directory) / filename
            if path.is_symlink() or not path.is_file():
                continue
            archive.add(
                path,
                arcname=str(Path(arcname) / relative / filename),
                recursive=False,
            )


def _postgres_env() -> dict:
    config = settings.DATABASES["default"]
    environment = os.environ.copy()
    if config.get("PASSWORD"):
        environment["PGPASSWORD"] = str(config["PASSWORD"])
    options = config.get("OPTIONS") or {}
    if options.get("sslmode"):
        environment.setdefault("PGSSLMODE", str(options["sslmode"]))
    environment.setdefault("PGCONNECT_TIMEOUT", "15")
    return environment


def _postgres_args() -> list[str]:
    config = settings.DATABASES["default"]
    args: list[str] = []
    if config.get("HOST"):
        args.extend(["--host", str(config["HOST"])])
    if config.get("PORT"):
        args.extend(["--port", str(config["PORT"])])
    if config.get("USER"):
        args.extend(["--username", str(config["USER"])])
    return args


def _run_pg(executable: str, args: list[str]) -> str:
    if executable not in {"pg_dump", "pg_restore"}:
        raise BackupError(f"Unsupported PostgreSQL helper: {executable}")
    path = shutil.which(executable)
    if path is None:
        raise BackupError(
            f"{executable} was not found. Install the PostgreSQL client "
            "tools in the container or on the host."
        )
    try:
        process = subprocess.run(
            [path, *args],
            env=_postgres_env(),
            capture_output=True,
            text=True,
            timeout=settings.PRESERVARR_BACKUP_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise BackupError(
            f"{executable} timed out after "
            f"{settings.PRESERVARR_BACKUP_TIMEOUT} seconds."
        ) from exc
    except OSError as exc:
        raise BackupError(f"Could not run {executable}: {exc}") from exc
    if process.returncode != 0:
        detail = (process.stderr or process.stdout or "").strip()
        raise BackupError(f"{executable} failed: {detail[:2000]}")
    return process.stdout


def _dump_sqlite(target: Path) -> None:
    database = _database_name()
    source = None
    close_source = False
    if database in {":memory:", ""} or "mode=memory" in database:
        connection.ensure_connection()
        source = connection.connection
    else:
        # Use a separate connection so the dump reflects committed data and
        # never depends on the state of an open request transaction.
        source = sqlite3.connect(
            database,
            timeout=int(
                (settings.DATABASES["default"].get("OPTIONS") or {}).get(
                    "timeout", 30
                )
            ),
        )
        close_source = True
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
        destination.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        result = destination.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise BackupError("The SQLite backup failed its integrity check.")
    finally:
        destination.close()
        if close_source:
            source.close()


def _dump_database(staging: Path) -> dict:
    engine = _engine()
    directory = staging / DATABASE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    if engine == "sqlite":
        target = directory / "database.sqlite3"
        _dump_sqlite(target)
    elif engine == "postgresql":
        target = directory / "database.dump"
        _run_pg(
            "pg_dump",
            [
                "--format=custom",
                "--compress=9",
                "--no-owner",
                "--no-privileges",
                "--file",
                str(target),
                *_postgres_args(),
                "--dbname",
                _database_name(),
            ],
        )
    else:  # pragma: no cover - both supported engines are handled above
        raise BackupError(
            f"Backups are not supported for the {engine} database engine."
        )
    return {
        "engine": engine,
        "path": str(target.relative_to(staging)),
        "bytes": target.stat().st_size,
        "sha256": _file_sha256(target),
    }


def _config_snapshot() -> dict:
    from django.forms.models import model_to_dict

    from apps.core.models import AppSetting

    return {
        "preservarr_version": settings.PRESERVARR_VERSION,
        "generated_at": timezone.now().isoformat(),
        "database_engine": _engine(),
        "app_setting": model_to_dict(AppSetting.get_solo()),
    }


def _target_path(prefix: str) -> Path:
    base = f"{prefix}{_timestamp()}-{_engine()}"
    candidate = backup_directory() / f"{base}.tar.gz"
    counter = 2
    while candidate.exists():
        candidate = backup_directory() / f"{base}-{counter}.tar.gz"
        counter += 1
    return candidate


def create_backup(
    *,
    include_database: bool = True,
    include_media: bool | None = None,
    include_dats: bool | None = None,
    prefix: str = BACKUP_PREFIX,
) -> dict:
    """Build a complete backup archive and return its metadata."""
    if include_media is None:
        include_media = settings.PRESERVARR_BACKUP_INCLUDE_MEDIA
    if include_dats is None:
        include_dats = settings.PRESERVARR_BACKUP_INCLUDE_DATS

    media_root = Path(settings.MEDIA_ROOT)
    dats_root = Path(settings.DATA_DIR) / "dats"
    target = _target_path(prefix)

    try:
        with tempfile.TemporaryDirectory(
            prefix="preservarr-backup-", dir=backup_directory()
        ) as temporary:
            staging = Path(temporary)
            manifest = {
                "format": FORMAT_VERSION,
                "preservarr_version": settings.PRESERVARR_VERSION,
                "created_at": timezone.now().isoformat(),
                "database": None,
                "files": {},
                "configuration": CONFIG_NAME,
            }

            if include_database:
                manifest["database"] = _dump_database(staging)

            config_path = staging / CONFIG_NAME
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(
                json.dumps(_config_snapshot(), indent=2, sort_keys=True),
                encoding="utf-8",
            )

            if include_media:
                manifest["files"]["media"] = _tree_stats(media_root)
            if include_dats:
                manifest["files"]["dats"] = _tree_stats(dats_root)

            with tarfile.open(target, "w:gz", compresslevel=6) as archive:
                if include_database:
                    database = manifest["database"]
                    archive.add(
                        staging / database["path"],
                        arcname=database["path"],
                        recursive=False,
                    )
                archive.add(
                    staging / CONFIG_NAME,
                    arcname=CONFIG_NAME,
                    recursive=False,
                )
                if include_media:
                    _add_tree(archive, media_root, MEDIA_DIR)
                if include_dats:
                    _add_tree(archive, dats_root, DATS_DIR)
                manifest_path = staging / MANIFEST_NAME
                manifest_path.write_text(
                    json.dumps(manifest, indent=2, sort_keys=True),
                    encoding="utf-8",
                )
                archive.add(
                    manifest_path, arcname=MANIFEST_NAME, recursive=False
                )
    except Exception:
        # Never leave a half-written archive that looks like a backup.
        target.unlink(missing_ok=True)
        raise

    return {
        "name": target.name,
        "size": target.stat().st_size,
        "created_at": manifest["created_at"],
        "engine": _engine(),
        "database": bool(manifest["database"]),
        "files": manifest["files"],
    }


def _read_manifest(path: Path) -> dict:
    try:
        with tarfile.open(path, "r:gz") as archive:
            member = archive.getmember(MANIFEST_NAME)
            handle = archive.extractfile(member)
            if handle is None:
                raise BackupError("The backup has no manifest.")
            return json.loads(handle.read().decode("utf-8"))
    except (KeyError, tarfile.TarError, OSError, ValueError) as exc:
        raise BackupError(f"Invalid backup archive: {exc}") from exc


def _parse_datetime(value: str | None):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed


def backup_path(name: str) -> Path:
    if not name or Path(name).name != name or not name.endswith(".tar.gz"):
        raise BackupError("Invalid backup name.")
    path = backup_directory() / name
    if not path.is_file():
        raise BackupError("Backup not found.")
    return path


def list_backups() -> list[dict]:
    entries: list[dict] = []
    for path in backup_directory().glob("*.tar.gz"):
        entry = {
            "name": path.name,
            "size": path.stat().st_size,
            "modified_at": datetime.fromtimestamp(
                path.stat().st_mtime, tz=dt_timezone.utc
            ),
            "valid": False,
            "error": "",
            "engine": "",
            "version": "",
            "database": False,
            "files": {},
            "created_at_dt": None,
        }
        try:
            manifest = _read_manifest(path)
            entry.update(
                {
                    "valid": True,
                    "created_at": manifest.get("created_at"),
                    "engine": manifest.get("database", {})
                    .get("engine", "")
                    if manifest.get("database")
                    else "",
                    "version": manifest.get("preservarr_version", ""),
                    "database": bool(manifest.get("database")),
                    "files": manifest.get("files", {}),
                    "format": manifest.get("format"),
                    "created_at_dt": _parse_datetime(
                        manifest.get("created_at")
                    ),
                }
            )
        except BackupError as exc:
            entry["error"] = str(exc)
        entries.append(entry)
    entries.sort(
        key=lambda item: item.get("created_at_dt") or item["modified_at"],
        reverse=True,
    )
    return entries


def storage_usage() -> dict:
    files = list(backup_directory().glob("*.tar.gz"))
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return {"count": len(files), "bytes": total}


def prune_backups(keep: int | None = None) -> list[str]:
    keep = settings.PRESERVARR_BACKUP_RETENTION if keep is None else keep
    keep = max(1, int(keep))
    candidates = sorted(
        backup_directory().glob(f"{BACKUP_PREFIX}*.tar.gz"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    removed = []
    for path in candidates[keep:]:
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            logger.warning("Could not remove old backup %s", path)
    return removed


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = []
    for chunk in str(value or "").split("."):
        digits = "".join(character for character in chunk if character.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _safe_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = []
    for member in archive.getmembers():
        name = member.name.replace("\\", "/")
        parts = Path(name).parts
        if name.startswith("/") or any(part == ".." for part in parts):
            raise BackupError(
                "The backup contains an unsafe file path and was rejected."
            )
        if member.issym() or member.islnk():
            raise BackupError("Backups with symbolic links are not supported.")
        if not (member.isfile() or member.isdir()):
            continue
        members.append(member)
    return members


def _extract_archive(
    path: Path, destination: Path, only: set[str] | None = None
) -> None:
    with tarfile.open(path, "r:gz") as archive:
        for member in _safe_members(archive):
            if only is not None and member.name not in only:
                continue
            target = destination / member.name
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            handle = archive.extractfile(member)
            if handle is None:
                continue
            with handle, target.open("wb") as output:
                shutil.copyfileobj(handle, output)


def _validate_database_dump(path: Path, manifest: dict) -> None:
    engine = manifest["database"].get("engine")
    if engine == "sqlite":
        try:
            check = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                result = check.execute("PRAGMA quick_check").fetchone()
            finally:
                check.close()
        except sqlite3.DatabaseError as exc:
            raise BackupError(f"The SQLite dump is not readable: {exc}") from exc
        if not result or result[0] != "ok":
            raise BackupError("The SQLite dump failed its integrity check.")
    elif engine == "postgresql":
        _run_pg("pg_restore", ["--list", str(path)])
    else:
        raise BackupError(f"Unknown database engine in backup: {engine}")


def validate_backup(path: Path | str) -> dict:
    path = Path(path)
    try:
        with tarfile.open(path, "r:gz") as archive:
            manifest_member = archive.getmember(MANIFEST_NAME)
            manifest_handle = archive.extractfile(manifest_member)
            if manifest_handle is None:
                raise BackupError("The backup has no manifest.")
            manifest = json.loads(manifest_handle.read().decode("utf-8"))
            members = {member.name for member in _safe_members(archive)}
    except BackupError:
        raise
    except (KeyError, tarfile.TarError, OSError, ValueError) as exc:
        raise BackupError(f"Invalid backup archive: {exc}") from exc

    if int(manifest.get("format", 0)) > FORMAT_VERSION:
        raise BackupError(
            "This backup uses a newer format than this Preservarr version."
        )
    current = _version_tuple(settings.PRESERVARR_VERSION)
    backup_version = _version_tuple(manifest.get("preservarr_version", ""))
    if backup_version and backup_version[:2] > current[:2]:
        raise BackupError(
            "This backup was created by a newer Preservarr version "
            f"({manifest.get('preservarr_version')}). Upgrade before restoring."
        )

    database = manifest.get("database")
    if database:
        if database.get("engine") != _engine():
            raise BackupError(
                "This backup contains a "
                f"{database.get('engine')} database and the instance uses "
                f"{_engine()}. Restore it on a matching database backend."
            )
        relative = database.get("path", "")
        if relative not in members:
            raise BackupError("The database dump is missing from the backup.")

    for key, prefix in (("media", MEDIA_DIR), ("dats", DATS_DIR)):
        if manifest.get("files", {}).get(key, {}).get("included"):
            if not any(
                name == prefix or name.startswith(f"{prefix}/")
                for name in members
            ):
                raise BackupError(
                    f"The {key} files declared in the manifest are missing."
                )

    if database:
        with tempfile.TemporaryDirectory(
            prefix="preservarr-validate-", dir=backup_directory()
        ) as temporary:
            staging = Path(temporary)
            _extract_archive(path, staging, only={database["path"]})
            _validate_database_dump(staging / database["path"], manifest)
    return manifest


def _swap_directory(source: Path, target: Path) -> tuple[Path, Path | None]:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = target.with_name(f".{target.name}.restore-old")
    counter = 2
    while backup.exists():
        backup = target.with_name(f".{target.name}.restore-old-{counter}")
        counter += 1
    previous = None
    if target.exists():
        target.rename(backup)
        previous = backup
    try:
        if source.exists():
            shutil.move(str(source), str(target))
        else:
            target.mkdir(parents=True, exist_ok=True)
    except Exception:
        if previous is not None and previous.exists() and not target.exists():
            previous.rename(target)
        raise
    return target, previous


def _revert_directory(target: Path, previous: Path | None) -> None:
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    if previous is not None and previous.exists():
        previous.rename(target)


def _restore_sqlite(dump: Path) -> None:
    connections.close_all()
    database = _database_name()
    if database in {":memory:", ""} or "mode=memory" in database:
        connection.ensure_connection()
        destination = connection.connection
        source = sqlite3.connect(dump)
        try:
            source.backup(destination)
            destination.commit()
        finally:
            source.close()
        return

    for suffix in ("-wal", "-shm"):
        stale = Path(f"{database}{suffix}")
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove stale SQLite file %s", stale)
    source = sqlite3.connect(dump)
    destination = sqlite3.connect(
        database,
        timeout=int(
            (settings.DATABASES["default"].get("OPTIONS") or {}).get(
                "timeout", 30
            )
        ),
    )
    try:
        source.backup(destination)
        destination.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        result = destination.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise BackupError(
                "The restored SQLite database failed its integrity check."
            )
    finally:
        source.close()
        destination.close()
        connections.close_all()


def _terminate_postgres_connections() -> None:
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_terminate_backend(pid) "
                "FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() "
                "AND backend_type = 'client backend'"
            )
    except Exception:  # pragma: no cover - permissions vary by host
        logger.warning(
            "Could not terminate other PostgreSQL connections before restore",
            exc_info=True,
        )


def _reset_postgres_connections() -> None:
    """Close Django wrappers and discard the psycopg connection pool.

    ``connections.close_all()`` only returns pooled connections to Django's
    ``psycopg_pool``.  Terminated or server-recycled connections left in the
    pool can then be handed out after restore, so close the pools as well.
    """
    connections.close_all()
    for conn in connections.all():
        if getattr(conn, "vendor", "") != "postgresql":
            continue
        close_pool = getattr(conn, "close_pool", None)
        if close_pool is not None:
            close_pool()


def _restore_postgres(dump: Path) -> None:
    _terminate_postgres_connections()
    _reset_postgres_connections()
    _run_pg(
        "pg_restore",
        [
            "--clean",
            "--if-exists",
            "--no-owner",
            "--no-privileges",
            "--single-transaction",
            *_postgres_args(),
            "--dbname",
            _database_name(),
            str(dump),
        ],
    )
    _reset_postgres_connections()


def _restore_database(dump: Path, manifest: dict) -> None:
    engine = manifest["database"].get("engine")
    if engine == "sqlite":
        _restore_sqlite(dump)
    elif engine == "postgresql":
        _restore_postgres(dump)
    else:  # pragma: no cover - validated earlier
        raise BackupError(f"Unsupported database engine: {engine}")


def _clear_caches() -> None:
    from django.core.cache import caches

    from apps.core.app_setting_cache import invalidate_app_setting_cache

    invalidate_app_setting_cache()
    for alias in caches:
        try:
            caches[alias].clear()
        except Exception:  # pragma: no cover - cache backend may be down
            logger.debug("Could not clear cache %s after restore", alias)


@contextmanager
def _restore_lock():
    """Keep two restores from touching the database and files at once."""
    path = Path(settings.DATA_DIR) / "restore.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BackupError(
                "Another restore is already running. Try again when it "
                "finishes."
            ) from exc
        yield
    finally:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


def restore_backup(path: Path | str) -> dict:
    with _restore_lock():
        return _restore_backup_locked(path)


def _restore_backup_locked(path: Path | str) -> dict:
    """Validate and restore a backup archive.

    A safety backup is created before anything is replaced. Files are swapped
    first and the database is restored last; if the database restore fails the
    previous files are put back, so a failed restore does not leave a mixture.
    """
    path = Path(path)
    manifest = validate_backup(path)
    files = manifest.get("files", {})
    safety = create_backup(
        prefix=PRE_RESTORE_PREFIX,
        include_database=bool(manifest.get("database")),
        include_media=bool(files.get("media", {}).get("included")),
        include_dats=bool(files.get("dats", {}).get("included")),
    )

    with tempfile.TemporaryDirectory(
        prefix="preservarr-restore-", dir=backup_directory()
    ) as temporary:
        staging = Path(temporary)
        _extract_archive(path, staging)

        media_root = Path(settings.MEDIA_ROOT)
        dats_root = Path(settings.DATA_DIR) / "dats"
        swapped: list[tuple[Path, Path | None]] = []
        database_restored = False
        try:
            files = manifest.get("files", {})
            if files.get("media", {}).get("included"):
                swapped.append(
                    _swap_directory(staging / MEDIA_DIR, media_root)
                )
            if files.get("dats", {}).get("included"):
                swapped.append(
                    _swap_directory(staging / DATS_DIR, dats_root)
                )
            if manifest.get("database"):
                _restore_database(
                    staging / manifest["database"]["path"], manifest
                )
                database_restored = True
        except Exception:
            for target, previous in reversed(swapped):
                _revert_directory(target, previous)
            raise

    for target, previous in swapped:
        if previous is not None:
            shutil.rmtree(previous, ignore_errors=True)

    if database_restored:
        try:
            call_command("migrate", interactive=False, verbosity=0)
        except Exception as exc:
            logger.exception("Migrations failed after restoring a backup")
            raise BackupError(
                "The backup was restored but applying migrations failed: "
                f"{exc}"
            ) from exc
    _clear_caches()
    return {
        "manifest": manifest,
        "safety_backup": safety["name"],
        "database_restored": database_restored,
        "files_restored": [str(target) for target, _ in swapped],
    }
