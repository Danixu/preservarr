"""Shared caches for derived catalogue data.

The Games landing page and the live platform stream ask for the same counters
over and over. Recomputing 1G1R and version grouping for every platform on
every request is expensive, so the results are cached globally and invalidated
through a version key when the catalogue changes.
"""

from __future__ import annotations

import hashlib
import time

from django.core.cache import caches

from apps.games.counts import platform_game_counts
from apps.games.regions import filtered_game_ids


def _cache():
    return caches["catalogue"]


CACHE_VERSION_KEY = "preservarr:catalogue:version"
CACHE_TTL = 300


def _cache_version() -> int:
    version = _cache().get(CACHE_VERSION_KEY)
    if version is None:
        # Use a time-based initial version so an evicted version key cannot
        # accidentally resurrect stale entries from a previous run.
        version = time.time_ns()
        _cache().set(CACHE_VERSION_KEY, version, timeout=None)
    return int(version)


def catalogue_cache_version() -> int:
    """Public revision for consumers that piggyback on catalogue changes."""
    return _cache_version()


def _cache_key(kind: str, platform_id: int) -> str:
    return f"preservarr:catalogue:{_cache_version()}:{kind}:{platform_id}"


def invalidate_catalogue_cache() -> None:
    """Invalidate every derived platform count and filtered ID list."""
    _cache().set(
        CACHE_VERSION_KEY,
        _cache_version() + 1,
        timeout=None,
    )


def cached_filtered_game_ids(platform):
    key = _cache_key("filtered-ids", platform.pk)
    cached = _cache().get(key)
    if cached is not None:
        return cached["value"]
    value = filtered_game_ids(platform)
    _cache().set(key, {"value": value}, timeout=CACHE_TTL)
    return value


def cached_platform_game_counts(platform) -> dict:
    key = _cache_key("counts", platform.pk)
    cached = _cache().get(key)
    if cached is not None:
        return cached
    counts = platform_game_counts(
        platform, game_ids=cached_filtered_game_ids(platform)
    )
    _cache().set(key, counts, timeout=CACHE_TTL)
    return counts


def cached_platforms_game_counts(platforms) -> dict[int, dict]:
    return {
        platform.pk: cached_platform_game_counts(platform)
        for platform in platforms
    }


def cached_platform_alphabet(platform, signature: str, builder):
    """Cache the letter navigation, including the active filters."""
    digest = hashlib.sha1(signature.encode("utf-8")).hexdigest()
    key = _cache_key(f"alphabet:{digest}", platform.pk)
    cached = _cache().get(key)
    if cached is not None:
        return [dict(entry) for entry in cached]
    value = builder()
    _cache().set(key, [dict(entry) for entry in value], timeout=CACHE_TTL)
    return value
