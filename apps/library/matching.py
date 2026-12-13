"""Shared ROM-to-catalogue matching used by scans, imports and downloads."""

from __future__ import annotations

from dataclasses import dataclass

from apps.games.models import Game
from apps.games.regions import filtered_game_ids
from apps.games.titles import (
    normalize_loose_title,
    normalize_release_title,
    normalize_variant_title,
)


@dataclass
class GameIndex:
    """Pre-computed indexes for one platform catalogue."""

    exact: dict[str, Game]
    normalized: dict[str, list[Game]]
    releases: dict[str, list[Game]]
    variants: dict[str, Game]
    loose: dict[str, list[Game]]

    def match_dat_entry(
        self, name: str, variant_group: str = ""
    ) -> Game | None:
        """Resolve a DAT entry to its catalogue game.

        Exact title first, then the explicit Retool variant group, then a
        normalised title only when there is a single candidate. Editions such
        as ``(Retro-Bit Generations)`` keep their own normalised key and never
        fall back to the retail game.

        A final fallback ignores region, revision and dump-format tags so a
        ``(+3)``, ``(128K)`` or ``[h Hack]`` dump still resolves to the clean
        catalogue title chosen for the game.
        """
        game = self.exact.get(name)
        if game is None and variant_group:
            candidate = self.variants.get(variant_group)
            if candidate is not None and normalize_loose_title(
                candidate.title
            ) == normalize_loose_title(name):
                game = candidate
        if game is None:
            candidates = self.normalized.get(
                normalize_variant_title(name), []
            )
            if len(candidates) == 1:
                game = candidates[0]
        if game is None:
            candidates = self.releases.get(normalize_release_title(name), [])
            if len(candidates) == 1:
                game = candidates[0]
        return game

    def match_loose_title(self, stem: str) -> Game | None:
        """Resolve a file without a DAT entry using its filename."""
        game = self.exact.get(stem)
        if game is None:
            candidates = self.loose.get(normalize_loose_title(stem), [])
            if len(candidates) == 1:
                game = candidates[0]
        return game


def build_game_index(platform) -> GameIndex:
    """Build the catalogue indexes for one platform."""
    exact: dict[str, Game] = {}
    normalized: dict[str, list[Game]] = {}
    releases: dict[str, list[Game]] = {}
    variants: dict[str, Game] = {}
    loose: dict[str, list[Game]] = {}
    if platform is not None:
        games = (
            Game.objects.filter(platform=platform)
            .select_related("platform")
            .only(
                "id",
                "title",
                "variant_group",
                "status",
                "region",
                "cover_path",
                "cover_remote_url",
                "platform__slug",
            )
        )
        for game in games:
            exact.setdefault(game.title, game)
            normalized.setdefault(
                normalize_variant_title(game.title), []
            ).append(game)
            releases.setdefault(
                normalize_release_title(game.title), []
            ).append(game)
            loose.setdefault(normalize_loose_title(game.title), []).append(
                game
            )
            if game.variant_group:
                variants.setdefault(game.variant_group, game)
    return GameIndex(exact, normalized, releases, variants, loose)


def game_is_allowed(platform, game: Game, allowed_ids=None) -> bool:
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
) -> Game | None:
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
) -> Game | None:
    """Resolve a file name without a DAT entry to a catalogue game."""
    if index is None:
        index = build_game_index(platform)
    return index.match_loose_title(stem)


__all__ = [
    "GameIndex",
    "build_game_index",
    "game_is_allowed",
    "resolve_dat_game",
    "resolve_loose_game",
]
