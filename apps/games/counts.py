"""Shared game counters used by platform cards and platform pages."""

from __future__ import annotations

from django.db.models import Count, Q

from apps.games.models import Game
from apps.library.models import GameFile

MISSING_STATUSES = (Game.Status.MISSING,)


def platform_game_counts(platform) -> dict:
    return Game.objects.filter(platform=platform).aggregate(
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


def platforms_game_counts(platform_ids) -> dict[int, dict]:
    rows = (
        Game.objects.filter(platform_id__in=platform_ids)
        .values("platform_id")
        .annotate(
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
    )
    return {row["platform_id"]: row for row in rows}


__all__ = ["platform_game_counts", "platforms_game_counts"]
