"""Find and delete temporary directories left behind by interrupted jobs."""

from __future__ import annotations

import shutil
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

TEMP_PREFIXES = (
    "tmp",
    "preservarr-import-",
    "preservarr-dat-",
    "preservarr-backup-",
    "preservarr-restore-",
    "preservarr-validate-",
    "preservarr-static-",
)
IMPORT_TEMP_PREFIX = "preservarr-import-"


def active_import_jobs(now=None):
    """Return recent queued/running import or download jobs.

    A download job can also call ``import_source`` and create an import
    workspace, so both job kinds protect temporary import folders.
    """
    from apps.core.models import BackgroundJob

    now = now or timezone.now()
    import_cutoff = now - timedelta(
        hours=max(
            1, int(getattr(settings, "PRESERVARR_IMPORT_TIMEOUT_HOURS", 24))
        )
    )
    download_cutoff = now - timedelta(
        hours=max(1, int(getattr(settings, "PRESERVARR_STALE_JOB_HOURS", 6)))
    )
    return BackgroundJob.objects.filter(
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
            BackgroundJob.Status.WAITING,
        ]
    ).filter(
        Q(
            kind=BackgroundJob.Kind.IMPORT,
            created_at__gte=import_cutoff,
        )
        | Q(
            kind=BackgroundJob.Kind.DOWNLOAD,
            created_at__gte=download_cutoff,
        )
    )


def default_cleanup_bases() -> list[Path]:
    bases = []
    for base in (
        Path(settings.DATA_DIR),
        Path(settings.PRESERVARR_BACKUP_DIR),
    ):
        base = base.expanduser()
        if not base.is_dir():
            continue
        try:
            resolved = base.resolve(strict=True)
        except OSError:
            continue
        if resolved not in bases:
            bases.append(resolved)
    return bases


def cleanup_temp_directories(
    bases=None,
    *,
    older_than_hours: float = 24.0,
    dry_run: bool = False,
    remove_imports_regardless_age: bool = False,
) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Delete stale temp directories and return (removed, errors)."""
    if bases is None:
        bases = default_cleanup_bases()
    resolved_bases: list[Path] = []
    for base in bases:
        base = Path(base).expanduser()
        if not base.is_dir():
            continue
        try:
            resolved = base.resolve(strict=True)
        except OSError:
            continue
        if resolved not in resolved_bases:
            resolved_bases.append(resolved)
    cutoff = time.time() - max(0.0, older_than_hours) * 3600
    candidates: list[Path] = []
    for base in resolved_bases:
        for path in base.iterdir():
            if not path.is_dir() or path.is_symlink():
                continue
            if not path.name.startswith(TEMP_PREFIXES):
                continue
            is_orphan_import = (
                remove_imports_regardless_age
                and path.name.startswith(IMPORT_TEMP_PREFIX)
            )
            if not is_orphan_import:
                try:
                    if path.stat().st_mtime > cutoff:
                        continue
                except OSError:
                    continue
            candidates.append(path)
    removed: list[Path] = []
    errors: list[tuple[Path, str]] = []
    for path in candidates:
        if dry_run:
            removed.append(path)
            continue
        try:
            shutil.rmtree(path)
        except OSError as exc:
            errors.append((path, str(exc)))
        else:
            removed.append(path)
    return removed, errors
