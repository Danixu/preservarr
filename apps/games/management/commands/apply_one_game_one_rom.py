"""Reapply the hard 1G1R filter to games already in the database."""

from django.core.management.base import BaseCommand

from apps.dats.game_sync import reapply_one_game_one_rom
from apps.platforms.models import Platform


class Command(BaseCommand):
    help = "Delete or recreate stored games so they match the 1G1R filter."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            action="append",
            help="Only reapply this platform slug (repeatable).",
        )

    def handle(self, *args, **options):
        platforms = Platform.objects.filter(managed=True)
        if options["platform"]:
            platforms = platforms.filter(slug__in=options["platform"])

        totals = {"created": 0, "removed": 0}
        for platform in platforms:
            result = reapply_one_game_one_rom(platform)
            totals["created"] += result.get("created", 0)
            totals["removed"] += result.get("removed", 0)
            self.stdout.write(
                f"{platform.name}: {result.get('created', 0)} added, "
                f"{result.get('removed', 0)} removed."
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {totals['created']} added, "
                f"{totals['removed']} removed."
            )
        )
