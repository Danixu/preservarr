"""Shared region priority helpers for 1G1R selection."""

from __future__ import annotations

REGION_CHOICES = [
    ("spain", "Spain"),
    ("europe", "Europe"),
    ("usa", "USA"),
    ("world", "World"),
    ("japan", "Japan"),
    ("germany", "Germany"),
    ("france", "France"),
    ("italy", "Italy"),
    ("brazil", "Brazil"),
    ("korea", "Korea"),
    ("australia", "Australia"),
    ("other", "Other"),
]
REGION_LABELS = dict(REGION_CHOICES)
VALID_REGIONS = set(REGION_LABELS)
DEFAULT_REGION_PRIORITY = ["usa", "europe", "world", "japan"]

REGION_MAP = {
    "usa": "usa",
    "europe": "europe",
    "japan": "japan",
    "world": "world",
    "germany": "germany",
    "france": "france",
    "spain": "spain",
    "italy": "italy",
    "brazil": "brazil",
    "korea": "korea",
    "australia": "australia",
    "canada": "other",
}


def map_region(value: str) -> str:
    """Map a DAT region name to one of the catalogue region codes."""
    lowered = (value or "").casefold()
    for name, region in REGION_MAP.items():
        if name in lowered:
            return region
    return "world"


def region_code(value: str, fallback: str = "other") -> str:
    """Map a region name, alias or variant_group value to a region code."""
    raw = (value or "").strip().lower()
    if not raw:
        return fallback if fallback in VALID_REGIONS else "other"
    if raw in VALID_REGIONS:
        return raw
    aliases = {
        "united states": "usa",
        "united kingdom": "europe",
        "great britain": "europe",
        "england": "europe",
        "pal": "europe",
        "ntsc": "usa",
        "canada": "other",
        "asia": "other",
        "china": "other",
        "taiwan": "other",
        "hong kong": "other",
        "netherlands": "other",
        "sweden": "other",
        "russia": "other",
        "denmark": "other",
        "norway": "other",
        "finland": "other",
        "portugal": "other",
        "poland": "other",
        "mexico": "other",
        "argentina": "other",
    }
    if raw in aliases:
        return aliases[raw]
    mapped = map_region(raw)
    if mapped in VALID_REGIONS:
        return mapped
    return fallback if fallback in VALID_REGIONS else "other"


def region_from_title(value: str) -> str:
    """Extract the first known regional tag from a release title."""
    from apps.games.titles import TAG_RE

    for match in TAG_RE.finditer(value or ""):
        inner = match.group(0)[1:-1]
        for part in inner.split(","):
            token = part.strip().lower()
            if not token:
                continue
            if token in VALID_REGIONS:
                return token
            if token in {"usa", "united states"}:
                return "usa"
            if token in {"europe", "united kingdom", "great britain", "pal"}:
                return "europe"
            if token in {"japan", "jp"}:
                return "japan"
            if token in {"world"}:
                return "world"
            if token in {"spain"}:
                return "spain"
            if token in {"germany"}:
                return "germany"
            if token in {"france"}:
                return "france"
            if token in {"italy"}:
                return "italy"
            if token in {"brazil"}:
                return "brazil"
            if token in {"korea"}:
                return "korea"
            if token in {"australia"}:
                return "australia"
    return ""


def default_region_priority() -> list[str]:
    return list(DEFAULT_REGION_PRIORITY)


def normalize_region_priority(values) -> list[str]:
    """Return a clean, duplicate-free list of known region codes."""
    if not values:
        return []
    if isinstance(values, str):
        values = [item.strip() for item in values.split(",")]
    cleaned = []
    for value in values:
        code = str(value).strip().lower()
        if code in VALID_REGIONS and code not in cleaned:
            cleaned.append(code)
    return cleaned


def _is_mame_platform(platform) -> bool:
    from apps.dats.mame_source import is_mame_platform

    return is_mame_platform(platform)


def effective_region_priority(platform) -> list[str]:
    """Region order a platform should use: global or its own override."""
    from apps.core.models import AppSetting

    if platform.use_global_one_game_one_rom:
        return normalize_region_priority(
            AppSetting.get_solo().one_game_one_rom_regions
        )
    return normalize_region_priority(platform.one_game_one_rom_regions)


STATUS_ORDER = {
    "owned": 0,
    "downloading": 1,
    "missing": 2,
    "ignored": 3,
}


def one_game_one_rom_enabled() -> bool:
    """Whether stored games should be hard-filtered by 1G1R."""
    from apps.core.models import AppSetting

    return bool(AppSetting.get_solo().one_game_one_rom_enabled)


def apply_one_game_one_rom(platform) -> int:
    """Delete stored games that the hard 1G1R filter would not keep.

    Games with files on disk are never removed: losing the catalogue entry
    would orphan an owned ROM. Returns the number of deleted games.
    """
    if _is_mame_platform(platform):
        # Arcade is one catalogue entry per MAME machine; regional and
        # revision grouping never apply.
        return 0
    if not one_game_one_rom_enabled():
        return 0
    if not getattr(platform, "group_variants", True):
        return 0
    priority = effective_region_priority(platform)
    if not priority:
        return 0
    keep = one_game_one_rom_ids(platform, priority)
    if keep is None:
        return 0

    return _delete_excluded(platform, keep)


def _delete_excluded(platform, keep) -> int:
    """Delete games outside ``keep`` that have no files on disk."""
    from apps.games.covers import delete_cover_file
    from apps.games.models import Game

    removable = (
        Game.objects.filter(platform=platform)
        .exclude(pk__in=keep)
        .exclude(files__isnull=False)
    )
    cover_paths = [
        path
        for path in removable.values_list("cover_path", flat=True)
        if path
    ]
    removed, _details = removable.delete()
    for path in cover_paths:
        delete_cover_file(path)
    return removed


def version_group_ids(
    platform, allowed_ids=None, *, across_regions: bool = False
) -> list[int] | None:
    """Return the Game IDs kept by the per-platform version grouping."""
    if _is_mame_platform(platform):
        return None
    if not getattr(platform, "group_game_versions", False):
        return None

    from django.db.models import Count

    from apps.games.models import Game
    from apps.games.titles import (
        release_group_key,
        version_group_key,
        version_rank,
    )

    queryset = Game.objects.filter(platform=platform)
    if allowed_ids is not None:
        queryset = queryset.filter(pk__in=allowed_ids)
    rows = queryset.annotate(file_count=Count("files")).values(
        "id",
        "variant_group",
        "title",
        "sort_title",
        "region",
        "file_count",
    )
    priority = (
        normalize_region_priority(effective_region_priority(platform))
        if across_regions
        else []
    )
    best_by_group: dict[str, tuple] = {}
    for row in rows:
        if across_regions:
            # 1G1R already chose one regional release per revision, but two
            # revisions can still come from different regions. Version
            # grouping must collapse them by base title as well.
            group = release_group_key(row["variant_group"], row["title"])
        else:
            group = version_group_key(row["title"])
        region = (row["region"] or "").lower()
        region_rank = (
            priority.index(region) if region in priority else len(priority)
        )
        # A version that already has files on disk must be the representative:
        # deleting it would orphan the ROM even when a "better" build exists.
        key = (
            0 if row["file_count"] else 1,
            region_rank,
            version_rank(row["title"]),
            row["sort_title"] or row["title"],
            row["id"],
        )
        current = best_by_group.get(group)
        if current is None or key < current[0]:
            best_by_group[group] = (key, row["id"])
    return [value[1] for value in best_by_group.values()]


def filtered_game_ids(platform) -> list[int] | None:
    """Apply the enabled 1G1R and version filters together."""
    if _is_mame_platform(platform):
        # Every MAME machine is its own catalogue entry; never collapse
        # clones/regional variants or revisions.
        return None
    regional = (
        one_game_one_rom_ids(
            platform, effective_region_priority(platform)
        )
        if one_game_one_rom_enabled()
        else None
    )
    versions = version_group_ids(
        platform,
        allowed_ids=regional,
        across_regions=regional is not None,
    )
    return versions if versions is not None else regional


def catalogue_games(platform, *, queryset=None, ids=None):
    """Return the Game queryset that follows the platform catalogue filters.

    Listings, imports, exports, auto-search and any other consumer that needs
    the platform's game list should use this helper instead of building its
    own subset of rows.
    """
    from apps.games.models import Game

    if queryset is None:
        queryset = Game.objects.filter(platform=platform)
    if ids is None:
        ids = filtered_game_ids(platform)
    if ids is not None:
        queryset = queryset.filter(pk__in=ids)
    return queryset


def apply_game_filters(platform) -> int:
    """Delete games excluded by the platform's active catalogue filters."""
    keep = filtered_game_ids(platform)
    if keep is None:
        return 0
    return _delete_excluded(platform, keep)


def one_game_one_rom_ids(platform, priority) -> list[int] | None:
    """Return the Game IDs kept by 1G1R, or ``None`` when it is disabled."""
    if _is_mame_platform(platform):
        return None
    if not getattr(platform, "group_variants", True):
        return None
    priority = normalize_region_priority(priority)
    if not priority:
        return None

    from django.db.models import Count

    from apps.games.models import Game
    from apps.games.titles import variant_group_key

    rows = (
        Game.objects.filter(platform=platform)
        .annotate(file_count=Count("files"))
        .values(
            "id",
            "variant_group",
            "region",
            "sort_title",
            "title",
            "status",
            "file_count",
        )
    )
    best_by_group: dict[str, tuple] = {}
    for row in rows:
        region = (row["region"] or "").lower()
        if region not in priority:
            # 1G1R is a hard filter, even when version grouping is enabled:
            # games from regions outside the list are not part of the
            # catalogue.
            continue
        rank = priority.index(region)
        group = variant_group_key(row["variant_group"], row["title"])
        # A regional variant that already has files on disk must remain the
        # representative of its group: choosing a missing release from a
        # higher-priority region would leave the owned game hidden and let
        # imports add a second copy of the same game.
        key = (
            0 if row["file_count"] else 1,
            rank,
            STATUS_ORDER.get(row["status"], 9),
            row["sort_title"] or row["title"],
            row["id"],
        )
        current = best_by_group.get(group)
        if current is None or key < current[0]:
            best_by_group[group] = (key, row["id"])
    return [value[1] for value in best_by_group.values()]
