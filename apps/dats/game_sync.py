"""Create Game rows from cached DAT entries.

The DAT is the catalogue source of truth: every unique game name becomes a
Game record the first time it is seen. Games already tracked keep their status
and metadata, so scans, downloads and manual edits are never overwritten.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction
from django.db.models import Count

from apps.core.utils import unique_slug_from
from apps.dats.mame_source import is_mame_platform
from apps.games.catalogue import (
    CatalogueRules,
    family_key,
    game_family_key,
    release_clean_title,
    release_region,
    representative_entry,
    selected_entry_families,
    stored_variant_group,
)
from apps.games.models import Game
from apps.games.regions import (
    STATUS_ORDER,
    apply_game_filters,
    map_region,
)
from apps.games.titles import (
    game_sort_title,
    normalize_loose_title,
    normalize_release_title,
    normalize_variant_title,
)


@dataclass(frozen=True, slots=True)
class _DatEntry:
    """Only the DAT columns needed by the catalogue builder."""

    name: str
    region: str
    variant_group: str


@dataclass(frozen=True, slots=True)
class _ArcadeMachine:
    """Only the machine fields needed to build Arcade Game rows."""

    name: str
    description: str = ""
    year: str = ""
    manufacturer: str = ""


def _selected_dat_entry_names(entries, priority, group_versions=False) -> set[str]:
    """Compatibility wrapper returning names kept by the unified flow."""
    from apps.games.catalogue import CatalogueRules, selected_entry_names

    priority = tuple(priority or ())
    rules = CatalogueRules(
        group_variants=True,
        group_versions=bool(group_versions),
        priority=priority,
    )
    return selected_entry_names(entries, rules)


def _set_catalogue_selection(platform, selected_names: set[str]) -> None:
    """Persist the catalogue filter on the cached DAT entries.

    Importers, scans, downloads and the targeted lookups resolve entries
    against this filtered database instead of recomputing 1G1R or reading the
    DAT again.
    """
    from apps.dats.index import invalidate_dat_index
    from apps.dats.models import DatGame

    signature = hashlib.sha256(
        "\n".join(sorted(selected_names)).encode("utf-8")
    ).hexdigest()
    if getattr(platform, "dat_selection_signature", "") == signature:
        return
    queryset = DatGame.objects.filter(dat__platform=platform)
    all_names = set(
        queryset.order_by()
        .values_list("name", flat=True)
        .distinct()
        .iterator()
    )
    current_unselected = set(
        queryset.filter(selected=False)
        .order_by()
        .values_list("name", flat=True)
        .distinct()
        .iterator()
    )
    to_unselect = sorted(all_names - selected_names)
    to_select = sorted(selected_names & current_unselected)
    from apps.dats.sync import _defer_sqlite_checkpoints

    with _defer_sqlite_checkpoints():
        for start in range(0, len(to_unselect), 1000):
            names = to_unselect[start : start + 1000]
            if not queryset.filter(
                name__in=names, selected=True
            ).exists():
                continue
            with transaction.atomic():
                queryset.filter(name__in=names).update(selected=False)
        for start in range(0, len(to_select), 1000):
            names = to_select[start : start + 1000]
            with transaction.atomic():
                queryset.filter(name__in=names).update(selected=True)
    from apps.platforms.models import Platform

    Platform.objects.filter(pk=platform.pk).update(
        dat_selection_signature=signature
    )
    platform.dat_selection_signature = signature
    invalidate_dat_index(platform.pk)


def _prune_games_not_in_dat(platform, dat_keys: set[str], rules) -> int:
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
    from apps.games.models import Game

    stale = [
        (game_id, cover_path)
        for game_id, title, variant_group, cover_path, romm_id in Game.objects.filter(
            platform=platform
        ).values_list(
            "id", "title", "variant_group", "cover_path", "romm_id"
        )
        if family_key(title or "", variant_group or "", rules) not in dat_keys
        and romm_id is None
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
    machines: dict[str, _ArcadeMachine] = {}
    for source in _arcade_dats(dat_file, extra_dat_files):
        rows = (
            source.machines.filter(
                runnable=True, is_bios=False, is_device=False
            )
            .order_by("name")
            .values_list("name", "description", "year", "manufacturer")
            .iterator()
        )
        for name, description, year, manufacturer in rows:
            if not name or name in machines:
                continue
            machines[name] = _ArcadeMachine(
                name=name,
                description=(description or "").strip(),
                year=year or "",
                manufacturer=manufacturer or "",
            )
    return machines


def _sync_arcade_games(
    platform, dat_file, extra_dat_files=None, *, machines=None
) -> dict:
    """Build the Arcade catalogue with one Game per MAME machine.

    Identity is the machine ``short_name`` and the visible title is the MAME
    ``description``.  Clone/BIOS/device relations are dependencies, not
    grouping keys, so 1G1R and version grouping are never applied.
    """
    if machines is None:
        machines = _arcade_machines(dat_file, extra_dat_files)
    from apps.games.exclusions import exclusion_index

    excluded = exclusion_index(platform)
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
        if excluded.matches(title=title, short_name=short_name):
            continue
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
    from apps.dats.models import DatGame
    from apps.games.cache import invalidate_catalogue_cache

    DatGame.objects.filter(dat__platform=platform).filter(
        selected=False
    ).update(selected=True)
    from apps.dats.index import invalidate_dat_index

    invalidate_dat_index(platform.pk)

    if to_create or to_update or removed:
        reindex_platform(platform)
    from apps.library.completion import refresh_platform_completion

    refresh_platform_completion(platform)
    invalidate_catalogue_cache()
    return {
        "created": len(to_create),
        "dat_entries": dat_entries,
        "removed": removed,
    }


def sync_games_from_dat(
    platform, dat_file=None, extra_dat_files=None
) -> dict:
    """Create/update one logical Game per DAT family through the shared flow.

    With grouping enabled, all discs/sides/tapes/revisions of the preferred
    regional release resolve to one Game. The preferred region and build are
    chosen once by :mod:`apps.games.catalogue`, parts have equal weight and
    are all retained. With grouping disabled every DAT release stays its own
    game under its original title.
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

    if is_mame_platform(platform):
        machines = _arcade_machines(dat_file, extra_dat_files)
        if machines:
            return _sync_arcade_games(
                platform, dat_file, extra_dat_files, machines=machines
            )

    rules = CatalogueRules.for_platform(platform)
    from apps.games.exclusions import exclusion_index

    excluded = exclusion_index(platform, rules)
    entries = []
    seen_names: set[str] = set()
    for source_dat in [dat_file, *extra_dat_files]:
        if source_dat is None or source_dat.pk is None:
            continue
        if getattr(source_dat, "source", "") == "tdc":
            # TDC stores millions of file rows per package with no region or
            # clone grouping; read distinct package names from the covering
            # index instead of fetching every table row.
            for name in (
                source_dat.entries.order_by()
                .values_list("name", flat=True)
                .distinct()
                .iterator()
            ):
                if name in seen_names:
                    continue
                seen_names.add(name)
                entries.append(_DatEntry(name, "", ""))
        else:
            for name, region, variant_group in (
                source_dat.entries.order_by()
                .values_list("name", "region", "variant_group")
                .distinct()
                .iterator()
            ):
                if name in seen_names:
                    continue
                seen_names.add(name)
                entries.append(_DatEntry(name, region, variant_group))

    from apps.games.models import Game, GameRommLink
    from apps.library.models import GameFile

    used_slugs = set(
        Game.objects.values_list("slug", flat=True).iterator()
    )
    to_create: list[Game] = []
    to_update: list[Game] = []
    removed = 0

    if rules.active:
        keep_region = not rules.priority
        existing = list(
            Game.objects.filter(platform=platform)
            .annotate(file_count=Count("files"))
            .order_by("pk")
        )
        existing_by_family: dict[str, list[Game]] = {}
        owned_regions: dict[str, set[str]] = {}
        for game in existing:
            key = game_family_key(game, rules)
            existing_by_family.setdefault(key, []).append(game)
            if game.file_count:
                region = (game.region or "").strip().lower()
                if region:
                    owned_regions.setdefault(key, set()).add(region)
        families = selected_entry_families(
            entries, rules, owned_regions=owned_regions
        )
        selection_owned = owned_regions
        if rules.priority and owned_regions:
            # Persist the hard 1G1R selection: regions outside the configured
            # priority are never imported, even when an old file exists.
            selection_owned = {
                family: {
                    region
                    for region in regions
                    if region in rules.priority
                }
                for family, regions in owned_regions.items()
            }
            selection_owned = {
                family: regions
                for family, regions in selection_owned.items()
                if regions
            }
        selection_families = (
            families
            if selection_owned is owned_regions
            else selected_entry_families(
                entries, rules, owned_regions=selection_owned
            )
        )
        _set_catalogue_selection(
            platform,
            {
                entry.name
                for selected_entries in selection_families.values()
                for entry in selected_entries
            },
        )

        for family, selected_entries in families.items():
            selected_entries = list(selected_entries)
            rep = representative_entry(selected_entries, rules)
            title = release_clean_title(
                rep, rules, keep_region=keep_region
            )
            if excluded.matches(title=title, family=family):
                continue
            region = release_region(
                rep.name,
                getattr(rep, "region", "") or "",
                rules.priority,
            )
            variant_group = stored_variant_group(rep)
            candidates = existing_by_family.pop(family, [])
            keeper = None
            extras: list[Game] = []
            if candidates:
                keeper = min(
                    candidates,
                    key=lambda game: (
                        0 if game.file_count else 1,
                        0 if (game.region or "").lower() == region else 1,
                        STATUS_ORDER.get(game.status, 9),
                        game.pk,
                    ),
                )
                extras = [game for game in candidates if game.pk != keeper.pk]
            if keeper is None:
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
                        match_variant_title=family,
                        match_release_title=normalize_release_title(title),
                        match_loose_title=normalize_loose_title(title),
                        slug=slug,
                        platform=platform,
                        region=region,
                        monitored=platform.monitored,
                        status=Game.Status.MISSING,
                        variant_group=variant_group,
                    )
                )
                continue
            if extras:
                extra_ids = [game.pk for game in extras]
                GameFile.objects.filter(game_id__in=extra_ids).update(
                    game_id=keeper.pk
                )
                GameRommLink.objects.filter(game_id__in=extra_ids).update(
                    game_id=keeper.pk
                )
                for extra in extras:
                    if keeper.romm_id is None and extra.romm_id is not None:
                        keeper.romm_id = extra.romm_id
                        extra.romm_id = None
                    if extra.cover_path:
                        from apps.games.covers import delete_cover_file

                        delete_cover_file(extra.cover_path)
                removed += len(extras)
                Game.objects.filter(pk__in=extra_ids).delete()
            changed = False
            if keeper.title != title:
                keeper.title = title
                keeper.sort_title = game_sort_title(title)
                changed = True
            if keeper.region != region:
                keeper.region = region
                changed = True
            if keeper.variant_group != variant_group:
                keeper.variant_group = variant_group
                changed = True
            if changed:
                keeper.match_variant_title = family
                keeper.match_release_title = normalize_release_title(
                    keeper.title
                )
                keeper.match_loose_title = normalize_loose_title(
                    keeper.title
                )
                to_update.append(keeper)

        if to_create:
            Game.objects.bulk_create(to_create, batch_size=1000)
        if to_update:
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
                    "romm_id",
                ],
                batch_size=1000,
            )

        dat_keys = {
            family_key(
                entry.name,
                getattr(entry, "variant_group", "") or "",
                rules,
            )
            for entry in entries
        }
        removed += _prune_games_not_in_dat(platform, dat_keys, rules)
        removed += apply_game_filters(platform)
    else:
        _set_catalogue_selection(
            platform, {entry.name for entry in entries}
        )
        existing_by_title: dict[str, list[Game]] = {}
        for game in Game.objects.filter(platform=platform).order_by("pk"):
            existing_by_title.setdefault(game.title, []).append(game)
        used_games: set[int] = set()
        seen: set[str] = set()
        for entry in entries:
            if entry.name in seen:
                continue
            seen.add(entry.name)
            if excluded.matches(
                title=entry.name,
                family=family_key(
                    entry.name, entry.variant_group, rules
                ),
            ):
                continue
            candidates = existing_by_title.get(entry.name, [])
            game = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.pk not in used_games
                ),
                None,
            )
            if game is not None:
                used_games.add(game.pk)
                if (
                    entry.variant_group
                    and game.variant_group != entry.variant_group
                ):
                    game.variant_group = entry.variant_group
                    to_update.append(game)
                continue
            slug = unique_slug_from(
                entry.name,
                used_slugs.__contains__,
                max_length=255,
                fallback="game",
            )
            used_slugs.add(slug)
            to_create.append(
                Game(
                    title=entry.name,
                    sort_title=game_sort_title(entry.name),
                    match_variant_title=family_key(
                        entry.name, entry.variant_group, rules
                    ),
                    match_release_title=normalize_release_title(
                        entry.name
                    ),
                    match_loose_title=normalize_loose_title(entry.name),
                    slug=slug,
                    platform=platform,
                    region=release_region(
                        entry.name,
                        getattr(entry, "region", "") or "",
                        rules.priority,
                    ),
                    monitored=platform.monitored,
                    status=Game.Status.MISSING,
                    variant_group=entry.variant_group,
                )
            )
        if to_create:
            Game.objects.bulk_create(to_create, batch_size=1000)
        if to_update:
            for game in to_update:
                game.match_variant_title = game_family_key(game, rules)
                game.match_release_title = normalize_release_title(
                    game.title
                )
                game.match_loose_title = normalize_loose_title(game.title)
            Game.objects.bulk_update(
                to_update,
                [
                    "variant_group",
                    "match_variant_title",
                    "match_release_title",
                    "match_loose_title",
                ],
                batch_size=1000,
            )
        dat_keys = {
            family_key(entry.name, entry.variant_group, rules)
            for entry in entries
        }
        removed += _prune_games_not_in_dat(platform, dat_keys, rules)

    from apps.core.search import reindex_platform
    from apps.games.cache import invalidate_catalogue_cache

    if to_create or to_update or removed:
        reindex_platform(platform)
    from apps.library.completion import refresh_platform_completion

    refresh_platform_completion(platform)
    invalidate_catalogue_cache()
    return {
        "created": len(to_create),
        "dat_entries": len(entries),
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
