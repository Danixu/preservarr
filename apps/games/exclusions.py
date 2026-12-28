"""Helpers for games the user deleted and source syncs must skip."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExclusionIndex:
    """Normalised identities of the excluded games for one platform."""

    titles: frozenset[str]
    families: frozenset[str]
    short_names: frozenset[str]

    def matches(
        self,
        *,
        title: str = "",
        family: str = "",
        short_name: str = "",
    ) -> bool:
        return bool(
            (title and title.casefold() in self.titles)
            or (family and family in self.families)
            or (short_name and short_name.casefold() in self.short_names)
        )


def exclude_games(games) -> None:
    """Persist exclusions for a user-triggered deletion of ``games``."""
    from apps.games.models import ExcludedGame

    rows = {}
    for game in games:
        if not getattr(game, "platform_id", None):
            continue
        title = game.title or ""
        variant_group = game.variant_group or ""
        short_name = game.short_name or ""
        key = (game.platform_id, title, variant_group, short_name)
        rows[key] = ExcludedGame(
            platform_id=game.platform_id,
            title=title,
            variant_group=variant_group,
            short_name=short_name,
        )
    if rows:
        ExcludedGame.objects.bulk_create(
            rows.values(), ignore_conflicts=True
        )


def exclusion_index(platform, rules=None) -> ExclusionIndex:
    """Load the exclusions of ``platform`` ready for sync comparisons."""
    from apps.games.catalogue import family_key
    from apps.games.models import ExcludedGame

    titles: set[str] = set()
    families: set[str] = set()
    short_names: set[str] = set()
    rows = ExcludedGame.objects.filter(platform=platform).values_list(
        "title", "variant_group", "short_name"
    )
    for title, variant_group, short_name in rows:
        if title:
            titles.add(title.casefold())
        if short_name:
            short_names.add(short_name.casefold())
        if rules is not None:
            families.add(
                family_key(title or "", variant_group or "", rules)
            )
    return ExclusionIndex(
        titles=frozenset(titles),
        families=frozenset(families),
        short_names=frozenset(short_names),
    )


def restore_excluded_game(exclusion, *, sync: bool = True) -> dict:
    """Remove an exclusion and recreate the game from the cached DAT."""
    from apps.dats.game_sync import sync_games_from_dat

    platform = exclusion.platform
    exclusion.delete()
    if not sync:
        return {"created": 0, "dat_entries": 0, "removed": 0}
    return sync_games_from_dat(platform)
