"""Single catalogue identity, grouping and filtering flow.

Every consumer (DAT sync, 1G1R/version filters, duplicates, matching and
downloads) derives a logical game family, its release variants and the
preferred release through this module. Keeping one implementation means a
disc/side/tape is always treated as an equal part of the same game, while
regions and revisions compete using the same ordering everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from apps.games.regions import (
    STATUS_ORDER,
    effective_region_priority,
    normalize_region_priority,
    one_game_one_rom_enabled,
    regions_from_text,
    regions_from_title,
)
from apps.games.titles import (
    clean_variant_group,
    normalize_build_title,
    normalize_exact_title,
    normalize_release_title,
    normalize_variant_title,
    release_part_marker,
    version_build_info,
)


@dataclass(frozen=True, slots=True)
class CatalogueRules:
    """How one platform groups and filters its catalogue."""

    group_variants: bool = True
    group_versions: bool = True
    priority: tuple[str, ...] = ()

    @property
    def group_regions(self) -> bool:
        """Whether 1G1R merges regional releases into one family."""
        return self.group_variants and bool(self.priority)

    @property
    def active(self) -> bool:
        return self.group_regions or self.group_versions

    @classmethod
    def for_platform(cls, platform, *, priority=None) -> "CatalogueRules":
        group_variants = bool(getattr(platform, "group_variants", True))
        group_versions = bool(
            getattr(platform, "group_game_versions", True)
        )
        if priority is None:
            priority = (
                tuple(effective_region_priority(platform))
                if group_variants and one_game_one_rom_enabled()
                else ()
            )
        else:
            priority = (
                tuple(normalize_region_priority(priority))
                if group_variants
                else ()
            )
        return cls(
            group_variants=group_variants,
            group_versions=group_versions,
            priority=tuple(priority),
        )


DEFAULT_RULES = CatalogueRules()


def release_regions(name: str, region: str = "") -> list[str]:
    """Every region a DAT entry belongs to, preferred attribute first.

    TOSEC/Redump/No-Intro titles may carry combined tags such as
    ``(Japan, Europe)`` and DAT region attributes may list several territories.
    Keeping all of them avoids dropping a European release just because its
    title starts with Japan.
    """
    attribute = regions_from_text(region or "")
    attribute_regions = [code for code in attribute if code != "world"]
    title_regions = regions_from_title(name or "")
    combined = attribute_regions + [
        code for code in title_regions if code not in attribute_regions
    ]
    if combined:
        return combined
    return attribute or title_regions or ["world"]


def release_region(
    name: str, region: str = "", priority: Iterable[str] = ()
) -> str:
    """Best region code for a DAT entry under the active priority."""
    regions = release_regions(name, region)
    for code in normalize_region_priority(priority):
        if code in regions:
            return code
    return regions[0] if regions else "world"


def game_regions(title: str, region: str = "") -> list[str]:
    """Every region known for a stored Game row.

    Stored rows may predate multi-region parsing, so the title tags are
    combined with the persisted region attribute.
    """
    regions = regions_from_title(title or "")
    for code in regions_from_text(region or ""):
        if code not in regions:
            regions.append(code)
    return regions or ["world"]


def family_key(
    name: str,
    variant_group: str = "",
    rules: CatalogueRules = DEFAULT_RULES,
) -> str:
    """Canonical logical-game family key (all parts/revisions/regions)."""
    if rules.group_regions:
        if rules.group_versions:
            if variant_group:
                key = normalize_release_title(variant_group)
                if key:
                    return key
            return normalize_release_title(name) or name.casefold()
        if variant_group:
            key = normalize_variant_title(variant_group)
            if key:
                return key
        return normalize_variant_title(name) or name.casefold()
    if rules.group_versions:
        return normalize_build_title(name) or name.casefold()
    return normalize_exact_title(name) or (name or "").casefold()


def variant_key(
    name: str,
    region: str = "",
    rules: CatalogueRules = DEFAULT_RULES,
) -> tuple:
    """Identity of one release variant inside a family.

    Parts share this key (disk/disc/side/tape markers are not included), so
    every part of the selected release is retained. Regions and revisions do
    differ here and therefore compete.
    """
    kind, numbers = version_build_info(name)
    return (
        (region or "").strip().lower(),
        kind,
        numbers,
    )


def variant_rank(
    name: str,
    region: str = "",
    rules: CatalogueRules = DEFAULT_RULES,
) -> tuple:
    """Sort key for release variants (lower is better).

    Region priority is honoured when 1G1R is active, then release kind
    (final > revision > prototype > alternate) and the highest build number.
    """
    priority = rules.priority
    region = (region or "").strip().lower()
    region_rank = priority.index(region) if region in priority else len(priority)
    kind, numbers = version_build_info(name)
    return (
        region_rank,
        kind,
        tuple(-number for number in numbers),
    )


def _dump_penalty(name: str) -> int:
    from apps.games.titles import _dump_penalty as penalty

    return penalty(name)


def entry_sort_key(name: str, region: str, rules: CatalogueRules) -> tuple:
    """Full deterministic order for one DAT entry inside its part."""
    region_rank, kind, negative_numbers = variant_rank(name, region, rules)
    return (
        region_rank,
        kind,
        negative_numbers,
        _dump_penalty(name),
        name.casefold(),
        name,
    )


def selected_entry_families(
    entries: Iterable,
    rules: CatalogueRules,
    *,
    owned_regions: Mapping[str, set[str]] | None = None,
) -> dict[str, list]:
    """Select the entries that belong to each active catalogue family.

    Returns ``{family_key: [selected entries]}``. For every family the best
    region and build win, and all distinct part markers (disc/side/tape/part)
    of that release are kept with equal weight. If another variant contains a
    part marker missing from the winner, its best entry is retained too so a
    multi-part set is never silently dropped.
    """
    owned_regions = owned_regions or {}
    by_family: dict[str, list[tuple[object, str]]] = {}
    for entry in entries:
        name = getattr(entry, "name", "") or ""
        entry_regions = release_regions(
            name, getattr(entry, "region", "") or ""
        )
        family = family_key(
            name, getattr(entry, "variant_group", "") or "", rules
        )
        owned = owned_regions.get(family, set())
        preferred = [
            code
            for code in rules.priority
            if code in entry_regions
        ] if rules.priority else []
        if preferred:
            region = preferred[0]
        elif rules.priority:
            if not (set(entry_regions) & owned):
                continue
            region = next(
                code for code in entry_regions if code in owned
            )
        else:
            region = entry_regions[0]
        by_family.setdefault(family, []).append((entry, region))

    selected: dict[str, list] = {}
    for family, items in by_family.items():
        # 1. Preferred region present in this family (1G1R ordering).
        regions = {}
        for entry, region in items:
            name = getattr(entry, "name", "") or ""
            key = entry_sort_key(name, region, rules)
            current = regions.get(region)
            if current is None or key < current:
                regions[region] = key
        if rules.group_regions and rules.priority:
            # Files already stored for a region outrank the region priority:
            # relabelling an owned release would orphan what the user has.
            owned = owned_regions.get(family, set()) & set(regions)
            best_region = min(
                regions,
                key=lambda region: (
                    0 if region in owned else 1,
                    rules.priority.index(region)
                    if region in rules.priority
                    else len(rules.priority),
                    regions[region],
                ),
            )
        else:
            # Regions are already part of the family key when not merging.
            best_region = min(regions, key=lambda region: regions[region])

        preferred = [
            (entry, region) for entry, region in items if region == best_region
        ]

        # 2. Choose the best entry for each part inside the preferred region.
        def best_per_part(group):
            best: dict[str, tuple[tuple, object]] = {}
            for entry, region in group:
                name = getattr(entry, "name", "") or ""
                marker = release_part_marker(name)
                key = entry_sort_key(name, region, rules)
                current = best.get(marker)
                if current is None or key < current[0]:
                    best[marker] = (key, entry)
            return {marker: value[1] for marker, value in best.items()}

        chosen = best_per_part(preferred)

        # 3. Never lose a part just because the preferred region has an
        #    incomplete or differently-tagged variant.
        if chosen:
            other = [
                (entry, region)
                for entry, region in items
                if region != best_region
            ]
            if other:
                missing = {
                    release_part_marker(getattr(entry, "name", "") or "")
                    for entry, _region in items
                } - set(chosen)
                if missing:
                    for marker in missing:
                        if not marker:
                            continue
                        candidates = [
                            (entry, region)
                            for entry, region in other
                            if release_part_marker(
                                getattr(entry, "name", "") or ""
                            )
                            == marker
                        ]
                        if not candidates:
                            continue
                        chosen[marker] = min(
                            candidates,
                            key=lambda pair: entry_sort_key(
                                getattr(pair[0], "name", "") or "",
                                pair[1],
                                rules,
                            ),
                        )[0]
        selected[family] = list(chosen.values())
    return selected


def selected_family_entries(
    entries: Iterable,
    rules: CatalogueRules,
    *,
    preferred_region: str = "",
) -> list:
    """Entries of the selected release variant for one logical family.

    Used by part-completeness and size checks so they only require the discs,
    sides or tapes of the chosen release, while still honouring an already
    owned lower-priority region. When filtering is disabled every entry is
    its own game and is returned unchanged.
    """
    entries = list(entries)
    if not entries or not rules.active:
        return entries
    owned: dict[str, set[str]] = {}
    region = (preferred_region or "").strip().lower()
    if region:
        for entry in entries:
            family = family_key(
                getattr(entry, "name", "") or "",
                getattr(entry, "variant_group", "") or "",
                rules,
            )
            owned.setdefault(family, set()).add(region)
    families = selected_entry_families(
        entries, rules, owned_regions=owned
    )
    return [
        entry
        for group in families.values()
        for entry in group
    ]


def selected_entry_names(entries: Iterable, rules: CatalogueRules) -> set[str]:
    """Names of every DAT entry kept by the catalogue selection."""
    if not rules.active:
        return {
            getattr(entry, "name", "") or ""
            for entry in entries
        }
    families = selected_entry_families(entries, rules)
    return {
        getattr(entry, "name", "") or ""
        for group in families.values()
        for entry in group
    }


def representative_entry(entries: Sequence, rules: CatalogueRules):
    """Deterministic representative entry for a selected family."""
    return min(
        entries,
        key=lambda entry: (
            release_part_marker(getattr(entry, "name", "") or "") or "",
            entry_sort_key(
                getattr(entry, "name", "") or "",
                release_region(
                    getattr(entry, "name", "") or "",
                    getattr(entry, "region", "") or "",
                    rules.priority,
                ),
                rules,
            ),
        ),
    )


def game_family_key(game, rules: CatalogueRules) -> str:
    return family_key(
        getattr(game, "title", "") or "",
        getattr(game, "variant_group", "") or "",
        rules,
    )


def selected_game_ids(
    platform,
    rules: CatalogueRules | None = None,
    *,
    allowed_ids: Iterable[int] | None = None,
) -> list[int] | None:
    """Game IDs kept by the single unified catalogue filter.

    Owned games always win over missing games in the same family (files are
    never hidden behind an unrelated missing release), then region priority,
    then the preferred revision/build. Parts are one Game row in this model,
    so every disc/side belongs to the kept row.
    """
    from django.db.models import Count

    from apps.dats.mame_source import is_mame_platform
    from apps.games.models import Game

    if platform is not None and is_mame_platform(platform):
        return None
    if rules is None:
        rules = CatalogueRules.for_platform(platform)
    if not rules.active:
        return None
    queryset = Game.objects.filter(platform=platform)
    if allowed_ids is not None:
        queryset = queryset.filter(pk__in=list(allowed_ids))
    rows = queryset.annotate(file_count=Count("files")).values(
        "id",
        "variant_group",
        "title",
        "sort_title",
        "region",
        "status",
        "file_count",
    )
    best_by_family: dict[str, tuple[tuple, int]] = {}
    for row in rows:
        title = row["title"] or ""
        regions = game_regions(title, row["region"] or "")
        if rules.priority:
            preferred = [code for code in rules.priority if code in regions]
            if not preferred:
                continue
            region = preferred[0]
        else:
            region = regions[0]
        family = family_key(title, row["variant_group"] or "", rules)
        region_rank = (
            rules.priority.index(region)
            if region in rules.priority
            else len(rules.priority)
        )
        kind, numbers = version_build_info(title)
        key = (
            0 if row["file_count"] else 1,
            region_rank,
            kind,
            tuple(-number for number in numbers),
            STATUS_ORDER.get(row["status"], 9),
            row["sort_title"] or title,
            row["id"],
        )
        current = best_by_family.get(family)
        if current is None or key < current[0]:
            best_by_family[family] = (key, row["id"])
    return [value[1] for value in best_by_family.values()]


def release_clean_title(entry, rules: CatalogueRules, *, keep_region: bool) -> str:
    """Display title for the stored logical Game row."""
    from apps.games.titles import clean_title

    name = getattr(entry, "name", "") or ""
    if rules.group_versions or release_part_marker(name):
        return clean_title(name, keep_region=keep_region)
    return name


def stored_variant_group(entry) -> str:
    """Canonical clone-group label stored on the Game row."""
    raw = getattr(entry, "variant_group", "") or ""
    return clean_variant_group(raw) if raw else ""


__all__ = [
    "CatalogueRules",
    "DEFAULT_RULES",
    "entry_sort_key",
    "family_key",
    "game_family_key",
    "release_clean_title",
    "release_region",
    "release_regions",
    "game_regions",
    "representative_entry",
    "selected_entry_families",
    "selected_entry_names",
    "selected_family_entries",
    "selected_game_ids",
    "stored_variant_group",
    "variant_key",
    "variant_rank",
]
