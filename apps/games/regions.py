"""Shared region priority helpers for 1G1R selection."""

from __future__ import annotations

import re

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


_REGION_ALIASES = {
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
    "jp": "japan",
}

_REGION_TOKEN_SPLIT_RE = re.compile(r"[,/;&|]+")


def region_code(value: str, fallback: str = "other") -> str:
    """Map a region name, alias or variant_group value to a region code."""
    raw = (value or "").strip().lower()
    if not raw:
        return fallback if fallback in VALID_REGIONS else "other"
    if raw in VALID_REGIONS:
        return raw
    if raw in _REGION_ALIASES:
        return _REGION_ALIASES[raw]
    mapped = map_region(raw)
    if mapped in VALID_REGIONS:
        return mapped
    return fallback if fallback in VALID_REGIONS else "other"


def regions_from_text(value: str) -> list[str]:
    """Return every known region code in a DAT attribute or tag value.

    Region fields and titles may list several territories, for example
    ``"USA / Europe"`` or ``"Japan, Europe"``. Keeping all of them lets the
    active priority pick the best one instead of dropping a release whose
    first tag is outside the priority.
    """
    codes: list[str] = []
    for part in _REGION_TOKEN_SPLIT_RE.split(str(value or "")):
        token = part.strip().lower()
        if not token:
            continue
        if token in VALID_REGIONS:
            code = token
        elif token in _REGION_ALIASES:
            code = _REGION_ALIASES[token]
        else:
            mapped = map_region(token)
            code = mapped if mapped != "world" else ""
        if code and code not in codes:
            codes.append(code)
    return codes


def regions_from_title(value: str) -> list[str]:
    """Extract every known regional tag from a release title, in order."""
    from apps.games.titles import TAG_RE

    codes: list[str] = []
    for match in TAG_RE.finditer(value or ""):
        inner = match.group(0)[1:-1]
        for code in regions_from_text(inner):
            if code not in codes:
                codes.append(code)
    return codes


def region_from_title(value: str) -> str:
    """Extract the first known regional tag from a release title."""
    codes = regions_from_title(value)
    return codes[0] if codes else ""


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
    from apps.games.catalogue import CatalogueRules, selected_game_ids

    if across_regions:
        rules = CatalogueRules.for_platform(platform)
        if not rules.priority:
            rules = CatalogueRules(
                group_variants=True,
                group_versions=True,
                priority=tuple(effective_region_priority(platform)),
            )
    else:
        rules = CatalogueRules(
            group_variants=False,
            group_versions=True,
            priority=(),
        )
    return selected_game_ids(platform, rules, allowed_ids=allowed_ids)


def filtered_game_ids(platform) -> list[int] | None:
    """Apply the platform's catalogue filters through the unified flow."""
    if _is_mame_platform(platform):
        # Every MAME machine is its own catalogue entry; never collapse
        # clones/regional variants or revisions.
        return None
    from apps.games.catalogue import CatalogueRules, selected_game_ids

    return selected_game_ids(platform, CatalogueRules.for_platform(platform))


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
    from apps.games.catalogue import CatalogueRules, selected_game_ids

    rules = CatalogueRules(
        group_variants=True,
        group_versions=bool(
            getattr(platform, "group_game_versions", True)
        ),
        priority=tuple(priority),
    )
    return selected_game_ids(platform, rules)
