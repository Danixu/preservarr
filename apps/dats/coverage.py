"""DAT coverage status and Libretro source discovery."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import PurePosixPath
from urllib.request import Request

from django.core.cache import cache
from django.utils import timezone

from apps.core.outbound import open_url, read_limited
from apps.dats.mame_source import is_mame_platform
from apps.dats.models import DatFile
from apps.dats.sources import (
    DAT_SOURCES,
    EXTRA_DAT_SOURCES,
    extra_sources_for,
    source_for,
)

UNMAPPED_CACHE_KEY = "preservarr:libretro:unmapped"
UNMAPPED_CACHE_SECONDS = 60 * 60 * 24
LIBRETRO_TREE_URL = (
    "https://api.github.com/repos/libretro/libretro-database/"
    "git/trees/master?recursive=1"
)
DAT_DIRECTORIES = (
    "dat/",
    "metadat/no-intro/",
    "metadat/redump/",
    "metadat/tosec/",
    "metadat/mame/",
)
STALE_DAYS = 7


def platform_coverage(platforms) -> list[dict]:
    """Describe the DAT state for each managed platform."""
    platform_ids = [platform.pk for platform in platforms]
    dat_files: dict[int, list[DatFile]] = {}
    for dat in DatFile.objects.filter(
        platform_id__in=platform_ids
    ).order_by("-is_primary", "pk"):
        dat_files.setdefault(dat.platform_id, []).append(dat)
    now = timezone.now()
    stale_cutoff = now - timedelta(days=STALE_DAYS)
    rows = []
    for platform in platforms:
        platform_dats = dat_files.get(platform.pk, [])
        dat_file = next(
            (item for item in platform_dats if item.is_primary),
            platform_dats[0] if platform_dats else None,
        )
        extra_dat_files = [
            item for item in platform_dats if item is not dat_file
        ]
        source = source_for(platform.slug)
        automatic = (
            is_mame_platform(platform)
            or source is not None
            or bool(extra_sources_for(platform.slug))
        )
        if dat_file is not None and dat_file.source == DatFile.Source.MANUAL:
            status = "manual"
        elif not automatic and dat_file is None:
            status = "no_source"
        elif dat_file is None or dat_file.checked_at is None:
            status = "missing"
        elif dat_file.checked_at < stale_cutoff:
            status = "stale"
        else:
            status = "ready"
        rows.append(
            {
                "platform": platform,
                "dat_file": dat_file,
                "dat_files": platform_dats,
                "extra_dat_files": extra_dat_files,
                "automatic_source": automatic,
                "status": status,
                "entries": dat_file.entry_count if dat_file else 0,
                "checked_at": dat_file.checked_at if dat_file else None,
                "updated_at": dat_file.updated_at if dat_file else None,
            }
        )
    return rows


def coverage_summary(rows) -> dict[str, int]:
    summary = {
        "ready": 0,
        "stale": 0,
        "manual": 0,
        "missing": 0,
        "no_source": 0,
    }
    for row in rows:
        summary[row["status"]] += 1
    return summary


def _fetch_tree() -> dict:
    request = Request(
        LIBRETRO_TREE_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Preservarr DAT coverage check",
        },
    )
    with open_url(request, timeout=30) as response:
        return json.loads(read_limited(response).decode("utf-8"))


def _available_dat_paths(tree: dict) -> list[str]:
    paths = []
    for item in tree.get("tree", []):
        path = item.get("path", "")
        if not path.endswith(".dat"):
            continue
        if any(path.startswith(directory) for directory in DAT_DIRECTORIES):
            paths.append(path)
    return paths


def get_unmapped_dat_files(*, refresh: bool = False) -> list[dict] | None:
    """Return Libretro DATs not referenced by the source map.

    ``None`` means the remote repository has not been checked yet. Pass
    ``refresh=True`` to query GitHub and update the cached result.
    """
    if not refresh:
        return cache.get(UNMAPPED_CACHE_KEY)

    tree = _fetch_tree()
    used_paths = {source.dat_path for source in DAT_SOURCES.values()}
    for sources in EXTRA_DAT_SOURCES.values():
        used_paths.update(source.dat_path for source in sources)
    used_names = {PurePosixPath(path).name for path in used_paths}
    unmapped = []
    for path in _available_dat_paths(tree):
        name = PurePosixPath(path).name
        if path in used_paths or name in used_names:
            continue
        unmapped.append({"path": path, "name": name})
    unmapped.sort(key=lambda item: item["name"].casefold())
    cache.set(UNMAPPED_CACHE_KEY, unmapped, timeout=UNMAPPED_CACHE_SECONDS)
    return unmapped
