"""Create Game rows from cached DAT entries.

The DAT is the catalogue source of truth: every unique game name becomes a
Game record the first time it is seen. Games already tracked keep their status
and metadata, so scans, downloads and manual edits are never overwritten.
"""

from __future__ import annotations

from django.utils.text import slugify

from apps.games.covers import normalize_cover_title
from apps.games.models import Game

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


def sync_games_from_dat(platform, dat_file=None) -> dict:
    """Create missing Game rows for the platform's DAT entries."""
    if dat_file is None:
        dat_file = getattr(platform, "dat_file", None)
    if dat_file is None:
        return {"created": 0, "dat_entries": 0}

    existing_by_title: dict[str, list[Game]] = {}
    for game in Game.objects.filter(platform=platform):
        key = normalize_cover_title(game.title)
        existing_by_title.setdefault(key, []).append(game)
    used_slugs = set(Game.objects.values_list("slug", flat=True))

    seen: set[str] = set()
    to_create = []
    to_update = []
    for entry in dat_file.entries.all().order_by("pk"):
        if entry.name in seen:
            continue
        seen.add(entry.name)
        key = normalize_cover_title(entry.name)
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
    return {"created": len(to_create), "dat_entries": len(seen)}
