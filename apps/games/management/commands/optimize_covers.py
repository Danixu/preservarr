"""Convert existing local covers to WebP to save disk space."""

from django.core.management.base import BaseCommand

from apps.games.covers import convert_covers_to_webp
from apps.games.models import Game


class Command(BaseCommand):
    help = "Re-encode local cover images as WebP."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            action="append",
            help="Only optimize this platform slug (repeatable).",
        )

    def handle(self, *args, **options):
        games = Game.objects.exclude(cover_path="").select_related("platform")
        if options["platform"]:
            games = games.filter(platform__slug__in=options["platform"])

        game_list = list(games)
        if not game_list:
            self.stdout.write(self.style.SUCCESS("No local covers to optimize."))
            return

        self.stdout.write(f"Converting {len(game_list)} covers to WebP…")
        result = convert_covers_to_webp(game_list)
        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {result['converted']} converted, "
                f"{result['skipped']} already WebP, "
                f"{result['failed']} failed."
            )
        )
