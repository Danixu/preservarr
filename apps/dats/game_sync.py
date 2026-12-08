"""Create Game rows from cached DAT entries.

The DAT is the catalogue source of truth: every unique game name becomes a
Game record the first time it is seen. Games already tracked keep their status
and metadata, so scans, downloads and manual edits are never overwritten.
"""

from __future__ import annotations

from django.utils.text import slugify

from apps.games.covers import normalize_cover_title
from apps.games.models import Game
from apps.games.regions import (
    apply_one_game_one_rom,
    effective_region_priority,
    one_game_one_rom_enabled,
)

REGION_MAP = {
    "usa": Game.Region.USA,
    "europe": Game.Region.EUROPE,
    "japan": Game.Region.JAPAN,
    "world": Game.Region.WORLD,
    "germany": Game.Region.GERMANY,
    "france": Game.Region.FRANCE,
    "spain": Game.Region.SPAIN,
    "italy": Game.Region.ITALY,
    "brazil": Game.Region.BRAZIL,
    "korea": Game.Region.KOREA,
    "australia": Game.Region.AUSTRALIA,
    "canada": Game.Region.OTHER,
}


def map_region(value: str) -> str:
    lowered = (value or "").casefold()
    for name, region in REGION_MAP.items():
        if name in lowered:
            return region
    return Game.Region.WORLD


def _sort_title(title: str) -> str:
    sort_title = title.lower().strip()
    for article in ("the ", "a ", "an "):
        if sort_title.startswith(article):
            return sort_title[len(article) :]
    return sort_title


def _unique_slug(title: str, used: set[str]) -> str:
    base = slugify(title)[:255] or "game"
    slug = base
    counter = 2
    while slug in used:
        suffix = f"-{counter}"
        slug = f"{base[: 255 - len(suffix)]}{suffix}"
        counter += 1
    used.add(slug)
    return slug


def _selected_dat_entry_names(entries, priority) -> set[str]:
    """Entry names that win 1G1R for their variant group.

    Only one entry per normalised title is kept, even when the DAT puts the
    regional variants in different clone groups (or in none at all).
    """
    best: dict[str, tuple] = {}
    for entry in entries:
        region = map_region(entry.region)
        if region not in priority:
            continue
        normalized = normalize_cover_title(entry.name)
        group = entry.variant_group or (
            f"title:{normalized}" if normalized else entry.name
        )
        rank = priority.index(region)
        key = (rank, _sort_title(entry.name), entry.name)
        current = best.get(group)
        if current is None or key < current[0]:
            best[group] = (key, entry.name, normalized)

    winners: dict[str, tuple] = {}
    for key, name, normalized in best.values():
        current = winners.get(normalized)
        if current is None or key < current[0]:
            winners[normalized] = (key, name)
    return {value[1] for value in winners.values()}


def sync_games_from_dat(platform, dat_file=None) -> dict:
    """Create missing Game rows for the platform's DAT entries.

    When the hard 1G1R filter is enabled only the winning release of each
    variant group is stored, and games that stopped matching the filter are
    removed from the database.
    """
    if dat_file is None:
        dat_file = getattr(platform, "dat_file", None)
    if dat_file is None:
        return {"created": 0, "dat_entries": 0, "removed": 0}

    priority = (
        effective_region_priority(platform)
        if one_game_one_rom_enabled()
        else []
    )
    entries = list(dat_file.entries.all().order_by("pk"))
    selected_names = (
        _selected_dat_entry_names(entries, priority) if priority else None
    )

    existing_by_title: dict[tuple[str, str], list[Game]] = {}
    for game in Game.objects.filter(platform=platform):
        key = (normalize_cover_title(game.title), game.region)
        existing_by_title.setdefault(key, []).append(game)
    used_slugs = set(Game.objects.values_list("slug", flat=True))

    # Pair selected entries first so an out-of-priority regional variant does
    # not consume the stored game that the filter wants to keep.
    if selected_names is not None:
        entries = [
            entry for entry in entries if entry.name in selected_names
        ] + [entry for entry in entries if entry.name not in selected_names]

    seen: set[str] = set()
    to_create = []
    to_update = []
    for entry in entries:
        if entry.name in seen:
            continue
        seen.add(entry.name)
        key = (normalize_cover_title(entry.name), map_region(entry.region))
        matches = existing_by_title.get(key)
        if matches:
            # Pair the DAT entry with an existing game (for example a demo
            # game or one imported before the DAT was available) instead of
            # creating a duplicate.
            game = matches.pop()
            if entry.variant_group and game.variant_group != entry.variant_group:
                game.variant_group = entry.variant_group
                to_update.append(game)
            continue
        if selected_names is not None and entry.name not in selected_names:
            continue
        to_create.append(
            Game(
                title=entry.name,
                sort_title=_sort_title(entry.name),
                slug=_unique_slug(entry.name, used_slugs),
                platform=platform,
                region=map_region(entry.region),
                monitored=platform.monitored,
                status=(
                    Game.Status.WANTED
                    if platform.search_missing
                    else Game.Status.MISSING
                ),
                variant_group=entry.variant_group,
            )
        )

    if to_create:
        Game.objects.bulk_create(to_create, batch_size=1000)
    if to_update:
        Game.objects.bulk_update(to_update, ["variant_group"], batch_size=1000)

    removed = apply_one_game_one_rom(platform) if priority else 0
    return {
        "created": len(to_create),
        "dat_entries": len(seen),
        "removed": removed,
    }


def reapply_one_game_one_rom(platform) -> dict:
    """Recompute the stored catalogue for a platform from its cached DAT."""
    dat_file = getattr(platform, "dat_file", None)
    if dat_file is None:
        return {
            "created": 0,
            "dat_entries": 0,
            "removed": apply_one_game_one_rom(platform),
        }
    return sync_games_from_dat(platform, dat_file)


def reapply_all_one_game_one_rom() -> dict:
    """Reapply 1G1R to every managed platform with a cached DAT."""
    from apps.platforms.models import Platform

    totals = {"created": 0, "removed": 0, "platforms": 0}
    for platform in Platform.objects.filter(managed=True):
        result = reapply_one_game_one_rom(platform)
        totals["created"] += result.get("created", 0)
        totals["removed"] += result.get("removed", 0)
        totals["platforms"] += 1
    return totals
