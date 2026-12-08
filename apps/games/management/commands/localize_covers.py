"""Download covers that older versions stored as external URLs."""

from django.core.management.base import BaseCommand

from apps.games.covers import localize_external_covers
from apps.games.models import Game


class Command(BaseCommand):
    help = "Download external cover URLs into data/media/covers/."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            action="append",
            help="Only localize this platform slug (repeatable).",
        )

    def handle(self, *args, **options):
        games = Game.objects.exclude(cover_remote_url="").select_related(
            "platform"
        )
        if options["platform"]:
            games = games.filter(platform__slug__in=options["platform"])

        game_list = list(games)
        if not game_list:
            self.stdout.write(self.style.SUCCESS("No external covers to localize."))
            return

        self.stdout.write(f"Downloading {len(game_list)} external covers…")
        result = localize_external_covers(game_list)
        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {result['updated']} localized, "
                f"{result['failed']} failed."
            )
        )
