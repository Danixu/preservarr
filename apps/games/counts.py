"""Shared game counters used by platform cards and platform pages."""

from __future__ import annotations

from django.db.models import Count, Q

from apps.games.models import Game
from apps.library.models import GameFile

MISSING_STATUSES = (Game.Status.MISSING,)


def platform_game_counts(platform, game_ids=None) -> dict:
    queryset = Game.objects.filter(platform=platform)
    if game_ids is not None:
        queryset = queryset.filter(pk__in=game_ids)
    return queryset.aggregate(
        total=Count("id", distinct=True),
        owned=Count(
            "id", filter=Q(status=Game.Status.OWNED), distinct=True
        ),
        missing=Count(
            "id", filter=Q(status__in=MISSING_STATUSES), distinct=True
        ),
        downloading=Count(
            "id", filter=Q(status=Game.Status.DOWNLOADING), distinct=True
        ),
        unverified=Count(
            "id",
            filter=Q(
                files__validation__in=[
                    GameFile.Validation.INVALID,
                    GameFile.Validation.UNVERIFIED,
                    GameFile.Validation.UNSUPPORTED,
                ]
            ),
            distinct=True,
        ),
    )


def platforms_game_counts(platforms) -> dict[int, dict]:
    """Counters for several platforms, respecting their active filters."""
    from apps.games.regions import filtered_game_ids

    result = {}
    for platform in platforms:
        result[platform.pk] = platform_game_counts(
            platform, game_ids=filtered_game_ids(platform)
        )
    return result


__all__ = ["platform_game_counts", "platforms_game_counts"]
