"""Shared ROM-to-catalogue matching used by scans, imports and downloads."""

from __future__ import annotations

from dataclasses import dataclass

from apps.dats.mame_source import is_mame_platform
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
    lookup_variant,
    lookup_variant_titles,
    lookup_release_titles,
    name: str,
    variant_group: str,
):
    """Shared DAT-entry -> catalogue-game precedence."""
    game = lookup_exact(name)
    if game is None and variant_group:
        candidate = lookup_variant(variant_group)
        if candidate is not None and normalize_loose_title(
            candidate.title
        ) == normalize_loose_title(name):
            game = candidate
    if game is None:
        candidates = lookup_variant_titles(normalize_variant_title(name))
        if len(candidates) == 1:
            game = candidates[0]
    if game is None:
        candidates = lookup_release_titles(normalize_release_title(name))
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


@dataclass
class GameIndex:
    """Pre-computed indexes for one platform catalogue."""

    exact: dict[str, GameRef]
    normalized: dict[str, list[GameRef]]
    releases: dict[str, list[GameRef]]
    variants: dict[str, GameRef]
    loose: dict[str, list[GameRef]]
    short_names: dict[str, GameRef] | None = None

    def match_dat_entry(
        self, name: str, variant_group: str = ""
    ) -> GameRef | None:
        """Resolve a DAT entry to its catalogue game."""
        if name and self.short_names:
            game = self.short_names.get(name)
            if game is not None:
                return game
        return _resolve_dat_entry(
            self.exact.get,
            self.variants.get,
            lambda key: self.normalized.get(key, []),
            lambda key: self.releases.get(key, []),
            name,
            variant_group,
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
    if platform is not None:
        rows = (
            Game.objects.filter(platform=platform)
            .order_by("pk")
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
            releases.setdefault(
                normalize_release_title(title), []
            ).append(game)
            loose.setdefault(normalize_loose_title(title), []).append(game)
            if variant_group:
                variants.setdefault(variant_group, game)
            if short_name:
                short_names.setdefault(short_name, game)
    return GameIndex(
        exact, normalized, releases, variants, loose, short_names
    )


class TargetedGameMatcher:
    """Resolve one DAT entry or filename to a catalogue game with SQL queries.

    Folder imports match files by CRC first, so they already know the DAT
    entry and only need the one catalogue row it belongs to. This matcher
    applies the same precedence as :class:`GameIndex` using the stored
    normalized title columns, keeping memory bounded to the current file.
    """

    __slots__ = ("platform",)

    def __init__(self, platform):
        self.platform = platform

    def _queryset(self):
        return Game.objects.filter(platform=self.platform).order_by("pk")

    def match_dat_entry(
        self, name: str, variant_group: str = ""
    ) -> Game | None:
        queryset = self._queryset()
        if name and is_mame_platform(self.platform):
            short_match = queryset.filter(short_name=name).first()
            if short_match is not None:
                return short_match
        return _resolve_dat_entry(
            lambda value: queryset.filter(title=value).first(),
            lambda value: queryset.filter(
                variant_group=value
            ).first(),
            lambda key: list(
                queryset.filter(match_variant_title=key)[:2]
            ),
            lambda key: list(
                queryset.filter(match_release_title=key)[:2]
            ),
            name,
            variant_group,
        )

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
    "game_is_allowed",
    "resolve_dat_game",
    "resolve_loose_game",
]
