"""Create Game rows from cached DAT entries.

The DAT is the catalogue source of truth: every unique game name becomes a
Game record the first time it is seen. Games already tracked keep their status
and metadata, so scans, downloads and manual edits are never overwritten.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from apps.core.utils import unique_slug_from
from apps.dats.mame_source import is_mame_platform
from apps.games.models import Game
from apps.games.regions import (
    apply_game_filters,
    effective_region_priority,
    map_region,
    one_game_one_rom_enabled,
)
from apps.games.titles import (
    clean_title,
    game_sort_title,
    normalize_dat_title,
    normalize_loose_title,
    normalize_release_title,
    normalize_variant_title,
    release_group_key,
    variant_group_key,
    version_group_key,
    version_rank,
)


@dataclass(frozen=True, slots=True)
class _DatEntry:
    """Only the DAT columns needed by the catalogue builder."""

    name: str
    region: str
    variant_group: str


def _selected_dat_entry_names(entries, priority, group_versions=False) -> set[str]:
    """Entry names that win 1G1R for their variant group.

    Entries are grouped by Retool's ``variant_group`` plus the normalised
    title, or by the normalised title alone when there is no clone list.
    Region, language and revision tags are ignored by that key; edition
    qualifiers are kept, so ``(USA)`` and ``(Europe)`` collapse but
    ``(Retro-Bit Generations)`` stays separate.

    With ``group_versions`` the key also ignores prototypes, hacks, demos and
    dump formats, so one entry remains per game. The retained entry is the
    best region, then the best build: a final release, then the highest
    revision, then the highest prototype.
    """
    best: dict[str, tuple] = {}
    for entry in entries:
        region = map_region(entry.region)
        if region not in priority:
            # 1G1R is a hard filter: a game released only outside the chosen
            # regions is not part of the catalogue.
            continue
        region_rank = priority.index(region)
        group = (
            release_group_key(entry.variant_group, entry.name)
            if group_versions
            else variant_group_key(entry.variant_group, entry.name)
        )
        if group_versions:
            rank = version_rank(entry.name)
            key = (
                region_rank,
                rank[0],
                rank[1],
                rank[2],
                game_sort_title(entry.name),
                entry.name,
            )
        else:
            key = (region_rank, game_sort_title(entry.name), entry.name)
        current = best.get(group)
        if current is None or key < current[0]:
            best[group] = (key, entry.name)
    return {value[1] for value in best.values()}


def _prune_games_not_in_dat(platform, dat_keys: set[str], key) -> int:
    """Delete games whose title is no longer present in the DAT.

    The DAT is the catalogue source of truth, except for games imported from
    RomM (``romm_id`` set), which are kept even when their title is absent from
    the DAT. Linked files are kept and become unmatched (the foreign key is
    ``SET_NULL``) so a later scan can relink them when the DAT contains the
    corresponding entry.
    """
    if not dat_keys:
        return 0
    from apps.games.covers import delete_cover_file

    stale = [
        (game_id, cover_path)
        for game_id, title, cover_path, romm_id in Game.objects.filter(
            platform=platform
        ).values_list("id", "title", "cover_path", "romm_id")
        if key(title) not in dat_keys and romm_id is None
    ]
    if not stale:
        return 0
    removed = 0
    for start in range(0, len(stale), 500):
        chunk = stale[start : start + 500]
        count, _details = Game.objects.filter(
            pk__in=[game_id for game_id, _cover in chunk]
        ).delete()
        removed += count
    for _game_id, cover_path in stale:
        if cover_path:
            delete_cover_file(cover_path)
    return removed


def _selected_version_entry_names(entries, allowed_names) -> set[str]:
    """Keep one entry per prototype/revision family."""
    best: dict[str, tuple] = {}
    for entry in entries:
        if entry.name not in allowed_names:
            continue
        group = version_group_key(entry.name)
        key = (version_rank(entry.name), game_sort_title(entry.name), entry.name)
        current = best.get(group)
        if current is None or key < current[0]:
            best[group] = (key, entry.name)
    return {value[1] for value in best.values()}


def _arcade_year(value: str) -> int | None:
    match = re.match(r"\s*(\d{4})", value or "")
    if not match:
        return None
    year = int(match.group(1))
    return year if 0 < year <= 9999 else None


def _arcade_dats(dat_file, extra_dat_files):
    return [
        source
        for source in (dat_file, *(extra_dat_files or ()))
        if source is not None and source.pk is not None
    ]


def _arcade_machines(dat_file, extra_dat_files):
    """Runnable non-BIOS/non-device MAME machines in catalogue order."""
    machines = {}
    for source in _arcade_dats(dat_file, extra_dat_files):
        for machine in source.machines.all().order_by("name"):
            if machine.name in machines:
                continue
            if (
                not machine.runnable
                or machine.is_bios
                or machine.is_device
            ):
                continue
            machines[machine.name] = machine
    return machines


def _sync_arcade_games(platform, dat_file, extra_dat_files=None) -> dict:
    """Build the Arcade catalogue with one Game per MAME machine.

    Identity is the machine ``short_name`` and the visible title is the MAME
    ``description``.  Clone/BIOS/device relations are dependencies, not
    grouping keys, so 1G1R and version grouping are never applied.
    """
    machines = _arcade_machines(dat_file, extra_dat_files)
    dat_entries = 0
    for source in _arcade_dats(dat_file, extra_dat_files):
        dat_entries += source.entries.count()

    existing = list(
        Game.objects.filter(platform=platform).order_by("pk")
    )
    existing_by_short: dict[str, list[Game]] = {}
    existing_by_title: dict[str, list[Game]] = {}
    for game in existing:
        if game.short_name:
            existing_by_short.setdefault(game.short_name, []).append(game)
        existing_by_title.setdefault(game.title, []).append(game)

    existing_by_file_stem: dict[str, list[Game]] = {}
    from apps.library.models import GameFile

    target_by_stem = {
        name.casefold(): name for name in machines
    }
    file_rows = (
        GameFile.objects.filter(root__platform=platform)
        .exclude(game__isnull=True)
        .values_list("game_id", "file_name", "relative_path")
    )
    games_by_id = {game.pk: game for game in existing}
    game_target_names: dict[int, set[str]] = {}
    for game_id, file_name, relative_path in file_rows:
        game = games_by_id.get(game_id)
        if game is None:
            continue
        stem = Path(file_name or relative_path or "").stem.casefold()
        bucket = existing_by_file_stem.setdefault(stem, [])
        if game not in bucket:
            bucket.append(game)
        target = target_by_stem.get(stem)
        if target:
            game_target_names.setdefault(game.pk, set()).add(target)

    def compatible_with(game: Game, short_name: str) -> bool:
        mapped = game_target_names.get(game.pk, set())
        return mapped <= {short_name}

    used_games: set[int] = set()

    def take_game(candidates) -> Game | None:
        for game in candidates or ():
            if game.pk not in used_games:
                used_games.add(game.pk)
                return game
        return None

    to_create: list[Game] = []
    to_update: list[Game] = []
    updated_fields: set[str] = set()
    used_slugs = set(
        Game.objects.values_list("slug", flat=True).iterator()
    )
    matched_names: set[str] = set()

    for machine in machines.values():
        short_name = (machine.name or "").strip()
        if not short_name:
            continue
        title = (
            (machine.description or "").strip() or short_name
        )
        matched_names.add(short_name)
        game = take_game(existing_by_short.get(short_name))
        if game is None:
            title_candidates = {
                candidate.pk: candidate
                for candidate in existing_by_title.get(title, [])
                + existing_by_title.get(short_name, [])
                if candidate.pk not in used_games
                and compatible_with(candidate, short_name)
            }
            if len(title_candidates) == 1:
                game = take_game(title_candidates.values())
        if game is None:
            stem_candidates = [
                candidate
                for candidate in existing_by_file_stem.get(
                    short_name.casefold(), []
                )
                if candidate.pk not in used_games
                and compatible_with(candidate, short_name)
            ]
            if len(stem_candidates) == 1:
                game = take_game(stem_candidates)

        year = _arcade_year(getattr(machine, "year", ""))
        manufacturer = (getattr(machine, "manufacturer", "") or "").strip()
        if game is not None:
            changed = False
            if game.short_name != short_name:
                game.short_name = short_name
                changed = True
            if game.title != title:
                game.title = title
                changed = True
            if game.variant_group:
                game.variant_group = ""
                changed = True
            if game.release_year is None and year:
                game.release_year = year
                changed = True
            if not game.developer and manufacturer:
                game.developer = manufacturer
                changed = True
            if not game.region:
                game.region = map_region(game.title)
                changed = True
            if changed:
                game.sort_title = game_sort_title(game.title)
                to_update.append(game)
                updated_fields.update(
                    {
                        "short_name",
                        "title",
                        "sort_title",
                        "variant_group",
                        "release_year",
                        "developer",
                        "region",
                    }
                )
            continue

        slug = unique_slug_from(
            title,
            used_slugs.__contains__,
            max_length=255,
            fallback="game",
        )
        used_slugs.add(slug)
        to_create.append(
            Game(
                title=title,
                short_name=short_name,
                sort_title=game_sort_title(title),
                match_variant_title=normalize_variant_title(title),
                match_release_title=normalize_release_title(title),
                match_loose_title=normalize_loose_title(title),
                slug=slug,
                platform=platform,
                region=map_region(title),
                release_year=year,
                developer=manufacturer,
                monitored=platform.monitored,
                status=Game.Status.MISSING,
                variant_group="",
            )
        )

    if to_create:
        Game.objects.bulk_create(to_create, batch_size=1000)
    if to_update:
        for game in to_update:
            game.match_variant_title = normalize_variant_title(game.title)
            game.match_release_title = normalize_release_title(game.title)
            game.match_loose_title = normalize_loose_title(game.title)
        Game.objects.bulk_update(
            to_update,
            [
                *sorted(updated_fields),
                "match_variant_title",
                "match_release_title",
                "match_loose_title",
            ],
            batch_size=1000,
        )

    removed = 0
    if matched_names:
        from apps.games.covers import delete_cover_file

        stale = [
            (game.pk, game.cover_path)
            for game in Game.objects.filter(platform=platform)
            if game.romm_id is None
            and (not game.short_name or game.short_name not in matched_names)
        ]
        if stale:
            for start in range(0, len(stale), 500):
                chunk = stale[start : start + 500]
                removed += Game.objects.filter(
                    pk__in=[game_id for game_id, _cover in chunk]
                ).delete()[0]
            for _game_id, cover_path in stale:
                if cover_path:
                    delete_cover_file(cover_path)

    # Keep library files associated by ZIP/short name; unmatched files stay
    # indexed as unmatched and are never deleted by the catalogue migration.
    relinked_games: set[int] = set()
    if matched_names:
        game_by_short = {
            name.casefold(): game_id
            for name, game_id in Game.objects.filter(
                platform=platform
            ).values_list("short_name", "pk")
            if name
        }
        orphan_files = GameFile.objects.filter(
            root__platform=platform, game__isnull=True
        ).only("pk", "file_name", "relative_path")
        for game_file in orphan_files:
            stem = Path(
                game_file.file_name or game_file.relative_path or ""
            ).stem.casefold()
            game_id = game_by_short.get(stem)
            if game_id:
                GameFile.objects.filter(pk=game_file.pk).update(
                    game_id=game_id
                )
                relinked_games.add(game_id)
        if relinked_games:
            Game.objects.filter(pk__in=relinked_games).exclude(
                status=Game.Status.OWNED
            ).update(status=Game.Status.OWNED)

    from apps.core.search import reindex_platform
    from apps.games.cache import invalidate_catalogue_cache

    if to_create or to_update or removed:
        reindex_platform(platform)
    invalidate_catalogue_cache()
    return {
        "created": len(to_create),
        "dat_entries": dat_entries,
        "removed": removed,
    }


def sync_games_from_dat(
    platform, dat_file=None, extra_dat_files=None
) -> dict:
    """Create missing Game rows for the platform's DAT entries.

    With **Group game versions** enabled (the default) every release that
    shares a base title becomes one Game with a clean display title, and the
    best build is chosen by region priority, release kind (final, revision,
    prototype, hack) and version number. With it disabled every distinct DAT
    release is kept as its own game.

    With the hard 1G1R filter enabled and regional grouping active, the best
    region represents each game, and games that stopped matching are removed.
    """
    if dat_file is None:
        dat_file = getattr(platform, "dat_file", None)
    # A failed DAT download can leave an unsaved ``DatFile`` attached to the
    # platform's reverse relation cache. It has no entries table yet, so treat
    # it as if no DAT existed.
    if dat_file is None or dat_file.pk is None:
        return {"created": 0, "dat_entries": 0, "removed": 0}
    if extra_dat_files is None:
        extra_dat_files = list(
            platform.dat_files.exclude(pk=dat_file.pk)
        )

    if is_mame_platform(platform) and _arcade_machines(
        dat_file, extra_dat_files
    ):
        return _sync_arcade_games(
            platform, dat_file, extra_dat_files
        )

    group_versions = getattr(platform, "group_game_versions", False)
    group_variants = getattr(platform, "group_variants", True)
    priority = (
        effective_region_priority(platform)
        if one_game_one_rom_enabled() and group_variants
        else []
    )
    entries = []
    seen_names: set[str] = set()
    for source_dat in [dat_file, *extra_dat_files]:
        if source_dat is None or source_dat.pk is None:
            continue
        for name, region, variant_group in source_dat.entries.order_by(
            "pk"
        ).values_list("name", "region", "variant_group").iterator():
            if name in seen_names:
                continue
            seen_names.add(name)
            entries.append(_DatEntry(name, region, variant_group))
    if priority:
        selected_names = _selected_dat_entry_names(
            entries, priority, group_versions
        )
    elif group_versions:
        selected_names = _selected_version_entry_names(
            entries, {entry.name for entry in entries}
        )
    else:
        selected_names = None
    # A grouped catalogue stores a clean display title. The region can be
    # dropped only when 1G1R already picked the preferred one.
    use_clean_title = group_versions and selected_names is not None
    keep_region = not priority

    existing_by_title: dict[str, list[Game]] = {}
    existing_by_key: dict[tuple[str, str], list[Game]] = {}
    existing_by_release: dict[str, list[Game]] = {}
    for game in Game.objects.filter(platform=platform).only(
        "id",
        "title",
        "sort_title",
        "region",
        "variant_group",
    ):
        existing_by_title.setdefault(game.title, []).append(game)
        key = (normalize_dat_title(game.title), game.region)
        existing_by_key.setdefault(key, []).append(game)
        if use_clean_title:
            existing_by_release.setdefault(
                normalize_release_title(game.title), []
            ).append(game)
    used_slugs = set(
        Game.objects.values_list("slug", flat=True).iterator()
    )

    # Pair selected entries first so an out-of-priority regional variant does
    # not consume the stored game that the filter wants to keep.
    if selected_names is not None:
        entries = [
            entry for entry in entries if entry.name in selected_names
        ] + [entry for entry in entries if entry.name not in selected_names]

    # Count how many distinct releases share a normalised title and region.
    # The fallback match is only unambiguous when both sides have exactly one.
    key_counts: dict[tuple[str, str], int] = {}
    unique_entries = {}
    for entry in entries:
        unique_entries.setdefault(entry.name, entry)
    for entry in unique_entries.values():
        key = (normalize_dat_title(entry.name), map_region(entry.region))
        key_counts[key] = key_counts.get(key, 0) + 1

    used_games: set[int] = set()

    def take_game(candidates) -> Game | None:
        while candidates:
            game = candidates.pop(0)
            if game.pk not in used_games:
                used_games.add(game.pk)
                return game
        return None

    seen: set[str] = set()
    to_create = []
    to_update = []
    for entry in entries:
        if entry.name in seen:
            continue
        seen.add(entry.name)
        # Prefer an exact title match so revisions and editions keep their own
        # game. Only reuse a region/title match when it is unambiguous.
        game = take_game(existing_by_title.get(entry.name, []))
        if game is None and use_clean_title:
            candidates = existing_by_release.get(
                normalize_release_title(entry.name), []
            )
            if len(candidates) == 1:
                game = take_game(candidates)
        if game is None:
            key = (normalize_dat_title(entry.name), map_region(entry.region))
            candidates = existing_by_key.get(key, [])
            if key_counts.get(key) == 1 and len(candidates) == 1:
                game = take_game(candidates)
        if game is not None:
            # Pair the DAT entry with an existing game (for example a demo
            # game or one imported before the DAT was available) instead of
            # creating a duplicate.
            changed = False
            if entry.variant_group and game.variant_group != entry.variant_group:
                game.variant_group = entry.variant_group
                changed = True
            if use_clean_title:
                title = clean_title(entry.name, keep_region=keep_region)
                if game.title != title:
                    game.title = title
                    game.sort_title = game_sort_title(title)
                    changed = True
                region = map_region(entry.region)
                if game.region != region:
                    game.region = region
                    changed = True
            if changed:
                to_update.append(game)
            continue
        if selected_names is not None and entry.name not in selected_names:
            continue
        title = (
            clean_title(entry.name, keep_region=keep_region)
            if use_clean_title
            else entry.name
        )
        slug = unique_slug_from(
            title,
            used_slugs.__contains__,
            max_length=255,
            fallback="game",
        )
        used_slugs.add(slug)
        to_create.append(
            Game(
                title=title,
                sort_title=game_sort_title(title),
                match_variant_title=normalize_variant_title(title),
                match_release_title=normalize_release_title(title),
                match_loose_title=normalize_loose_title(title),
                slug=slug,
                platform=platform,
                region=map_region(entry.region),
                monitored=platform.monitored,
                status=Game.Status.MISSING,
                variant_group=entry.variant_group,
            )
        )

    if to_create:
        Game.objects.bulk_create(to_create, batch_size=1000)
    if to_update:
        for game in to_update:
            game.match_variant_title = normalize_variant_title(game.title)
            game.match_release_title = normalize_release_title(game.title)
            game.match_loose_title = normalize_loose_title(game.title)
        Game.objects.bulk_update(
            to_update,
            [
                "title",
                "sort_title",
                "match_variant_title",
                "match_release_title",
                "match_loose_title",
                "region",
                "variant_group",
            ],
            batch_size=1000,
        )

    removed = (
        apply_game_filters(platform) if selected_names is not None else 0
    )
    if selected_names is not None:
        dat_keys = {normalize_release_title(entry.name) for entry in entries}
        removed += _prune_games_not_in_dat(
            platform, dat_keys, normalize_release_title
        )
    else:
        removed += _prune_games_not_in_dat(
            platform, {entry.name for entry in entries}, lambda title: title
        )
    from apps.core.search import reindex_platform
    from apps.games.cache import invalidate_catalogue_cache

    if to_create or to_update or removed:
        reindex_platform(platform)
    invalidate_catalogue_cache()
    return {
        "created": len(to_create),
        "dat_entries": len(seen),
        "removed": removed,
    }


def reapply_one_game_one_rom(platform) -> dict:
    """Recompute the stored catalogue for a platform from its cached DAT."""
    dat_file = getattr(platform, "dat_file", None)
    if dat_file is None or dat_file.pk is None:
        return {
            "created": 0,
            "dat_entries": 0,
            "removed": apply_game_filters(platform),
        }
    return sync_games_from_dat(platform, dat_file)
