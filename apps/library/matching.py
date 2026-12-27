"""Shared ROM-to-catalogue matching used by scans, imports and downloads."""

from __future__ import annotations

from dataclasses import dataclass

from apps.dats.mame_source import is_mame_platform
from apps.games.catalogue import CatalogueRules, family_key
from apps.games.models import Game
from apps.games.regions import filtered_game_ids
from apps.games.titles import (
    normalize_loose_title,
    normalize_release_title,
    normalize_variant_title,
)


@dataclass(frozen=True, slots=True)
class GameRef:
    """Lightweight catalogue entry used while matching files."""

    pk: int
    title: str
    variant_group: str = ""
    status: str = ""
    short_name: str = ""


def _resolve_dat_entry(
    lookup_exact,
    lookup_family,
    lookup_release,
    name: str,
    variant_group: str,
    rules: CatalogueRules,
):
    """Shared DAT-entry -> catalogue-game precedence.

    Exact title wins for ungrouped catalogues; grouped entries resolve to
    their logical family so every disc/side/tape maps to the same Game row.
    """
    game = lookup_exact(name)
    if game is None:
        candidates = lookup_family(
            family_key(name, variant_group, rules)
        )
        if candidates:
            game = candidates[0]
    if game is None:
        candidates = lookup_release(normalize_release_title(name))
        if len(candidates) == 1:
            game = candidates[0]
    return game


def _resolve_loose_title(lookup_exact, lookup_many, stem: str):
    game = lookup_exact(stem)
    if game is None:
        candidates = lookup_many(normalize_loose_title(stem))
        if len(candidates) == 1:
            game = candidates[0]
    return game


def dat_entry_is_allowed(platform, name: str) -> bool:
    """Whether a DAT entry survived the stored catalogue selection.

    Platforms without cached DAT rows (for example manually built catalogues
    in tests) keep the previous title-based fallback. Once a DAT exists, an
    excluded entry is never resolved to another regional game in its family.
    """
    if platform is None or is_mame_platform(platform):
        return True
    from apps.dats.models import DatGame

    queryset = DatGame.objects.filter(dat__platform=platform, name=name)
    if not queryset.exists():
        return True
    return queryset.filter(selected=True).exists()


def _catalogue_allowed_ids(platform):
    """Game IDs kept by the stored catalogue selection.

    Once DAT sync has marked entries as excluded, matching must use only the
    games that survived the filter. Platforms whose cached DAT has not been
    filtered yet (for example manual fixtures) keep all their games so the
    stored DAT-entry selection remains the single authority.
    """
    if platform is None or is_mame_platform(platform):
        return None
    from apps.dats.models import DatGame

    if not DatGame.objects.filter(
        dat__platform=platform, selected=False
    ).exists():
        return None
    return filtered_game_ids(platform)


@dataclass
class GameIndex:
    """Pre-computed indexes for one platform catalogue."""

    exact: dict[str, GameRef]
    normalized: dict[str, list[GameRef]]
    releases: dict[str, list[GameRef]]
    variants: dict[str, GameRef]
    loose: dict[str, list[GameRef]]
    short_names: dict[str, GameRef] | None = None
    rules: CatalogueRules = CatalogueRules()
    families: dict[str, list[GameRef]] = None  # type: ignore[assignment]
    platform: object | None = None

    def __post_init__(self):
        if self.families is None:
            self.families = {}

    def match_dat_entry(
        self,
        name: str,
        variant_group: str = "",
        *,
        selected: bool | None = None,
    ) -> GameRef | None:
        """Resolve a DAT entry to its catalogue game."""
        if selected is None:
            selected = dat_entry_is_allowed(self.platform, name)
        if not selected:
            return None
        if name and self.short_names:
            game = self.short_names.get(name)
            if game is not None:
                return game
        return _resolve_dat_entry(
            self.exact.get,
            lambda key: self.families.get(key, []),
            lambda key: self.releases.get(key, []),
            name,
            variant_group,
            self.rules,
        )

    def match_loose_title(self, stem: str) -> GameRef | None:
        """Resolve a file without a DAT entry using its filename."""
        if stem and self.short_names:
            game = self.short_names.get(stem)
            if game is not None:
                return game
        return _resolve_loose_title(
            self.exact.get,
            lambda key: self.loose.get(key, []),
            stem,
        )

    def match_titles(self, titles) -> GameRef | None:
        """Resolve the first matching title using the shared precedence."""
        titles = [title for title in titles if title]
        for title in titles:
            game = self.exact.get(title)
            if game is not None:
                return game
        for title in titles:
            candidates = self.families.get(
                family_key(title, "", self.rules), []
            )
            if len(candidates) == 1:
                return candidates[0]
        for mapping, normalize in (
            (self.releases, normalize_release_title),
            (self.loose, normalize_loose_title),
        ):
            candidates = {
                candidate.pk: candidate
                for title in titles
                for candidate in mapping.get(normalize(title), [])
            }
            if len(candidates) == 1:
                return next(iter(candidates.values()))
        return None


def build_game_index(platform) -> GameIndex:
    """Build lightweight catalogue indexes for one platform."""
    exact: dict[str, GameRef] = {}
    normalized: dict[str, list[GameRef]] = {}
    releases: dict[str, list[GameRef]] = {}
    variants: dict[str, GameRef] = {}
    loose: dict[str, list[GameRef]] = {}
    short_names: dict[str, GameRef] = {}
    families: dict[str, list[GameRef]] = {}
    rules = (
        CatalogueRules.for_platform(platform)
        if platform is not None
        else CatalogueRules()
    )
    if platform is not None:
        queryset = Game.objects.filter(platform=platform)
        allowed_ids = _catalogue_allowed_ids(platform)
        if allowed_ids is not None:
            queryset = queryset.filter(pk__in=allowed_ids)
        rows = (
            queryset.order_by("pk")
            .values_list(
                "id", "title", "variant_group", "status", "short_name"
            )
            .iterator()
        )
        for game_id, title, variant_group, status, short_name in rows:
            game = GameRef(
                game_id,
                title,
                variant_group or "",
                status,
                short_name or "",
            )
            exact.setdefault(title, game)
            normalized.setdefault(
                normalize_variant_title(title), []
            ).append(game)
            families.setdefault(
                family_key(title, variant_group or "", rules), []
            ).append(game)
            releases.setdefault(
                normalize_release_title(title), []
            ).append(game)
            loose.setdefault(normalize_loose_title(title), []).append(game)
            if variant_group:
                variants.setdefault(variant_group, game)
            if short_name:
                short_names.setdefault(short_name, game)
    return GameIndex(
        exact,
        normalized,
        releases,
        variants,
        loose,
        short_names,
        rules=rules,
        families=families,
        platform=platform,
    )


class TargetedGameMatcher:
    """Resolve one DAT entry or filename to a catalogue game with SQL queries.

    Folder imports match files by CRC first, so they already know the DAT
    entry and only need the one catalogue row it belongs to. This matcher
    applies the same precedence as :class:`GameIndex` using the stored
    normalised family/title columns, keeping memory bounded to each file.
    """

    __slots__ = ("platform", "_allowed_ids", "_allowed_ready")

    def __init__(self, platform):
        self.platform = platform
        self._allowed_ids = None
        self._allowed_ready = False

    def _allowed(self):
        if not self._allowed_ready:
            self._allowed_ids = _catalogue_allowed_ids(self.platform)
            self._allowed_ready = True
        return self._allowed_ids

    def _queryset(self):
        queryset = Game.objects.filter(platform=self.platform).order_by("pk")
        allowed_ids = self._allowed()
        if allowed_ids is not None:
            queryset = queryset.filter(pk__in=allowed_ids)
        return queryset

    def match_dat_entry(
        self,
        name: str,
        variant_group: str = "",
        *,
        selected: bool | None = None,
    ) -> Game | None:
        if selected is None:
            selected = dat_entry_is_allowed(self.platform, name)
        if not selected:
            return None
        queryset = self._queryset()
        if name and is_mame_platform(self.platform):
            short_match = queryset.filter(short_name=name).first()
            if short_match is not None:
                return short_match
        rules = CatalogueRules.for_platform(self.platform)
        game = queryset.filter(title=name).first()
        if game is not None:
            return game
        family = family_key(name, variant_group, rules)
        candidates = list(queryset.filter(match_variant_title=family)[:2])
        if candidates:
            return candidates[0]
        key = normalize_release_title(name)
        candidates = list(
            queryset.filter(match_release_title=key)[:2]
        )
        if len(candidates) == 1:
            return candidates[0]
        return None

    def match_loose_title(self, stem: str) -> Game | None:
        queryset = self._queryset()
        if stem and is_mame_platform(self.platform):
            short_match = queryset.filter(short_name=stem).first()
            if short_match is not None:
                return short_match
        return _resolve_loose_title(
            lambda value: queryset.filter(title=value).first(),
            lambda key: list(
                queryset.filter(match_loose_title=key)[:2]
            ),
            stem,
        )


def game_is_allowed(platform, game: GameRef, allowed_ids=None) -> bool:
    """Whether a game survives the platform's active catalogue filters."""
    if allowed_ids is None:
        allowed_ids = filtered_game_ids(platform)
    return allowed_ids is None or game.pk in set(allowed_ids)


def resolve_dat_game(
    platform,
    name: str,
    variant_group: str = "",
    *,
    index: GameIndex | None = None,
    allowed_ids=None,
    only_allowed: bool = False,
) -> GameRef | None:
    """Resolve a DAT entry and optionally require it to pass the filters."""
    if index is None:
        index = build_game_index(platform)
    game = index.match_dat_entry(name, variant_group)
    if game is None:
        return None
    if only_allowed and not game_is_allowed(platform, game, allowed_ids):
        return None
    return game


def resolve_loose_game(
    platform,
    stem: str,
    *,
    index: GameIndex | None = None,
) -> GameRef | None:
    """Resolve a file name without a DAT entry to a catalogue game."""
    if index is None:
        index = build_game_index(platform)
    return index.match_loose_title(stem)


__all__ = [
    "GameIndex",
    "GameRef",
    "TargetedGameMatcher",
    "build_game_index",
    "dat_entry_is_allowed",
    "game_is_allowed",
    "resolve_dat_game",
    "resolve_loose_game",
]
