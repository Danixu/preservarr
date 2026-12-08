"""Refresh game metadata from ScreenScraper."""

from django.core.management.base import BaseCommand, CommandError

from apps.games.metadata import (
    metadata_provider,
    screen_scraper_configured,
    update_platform_metadata,
)
from apps.platforms.models import Platform


class Command(BaseCommand):
    help = "Download descriptions and metadata for stored games."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            action="append",
            help="Only update this platform slug (repeatable).",
        )

    def handle(self, *args, **options):
        if (
            metadata_provider() != "demo"
            and not screen_scraper_configured()
        ):
            raise CommandError(
                "Configure the ScreenScraper credentials in Settings first."
            )

        platforms = Platform.objects.filter(managed=True)
        if options["platform"]:
            platforms = platforms.filter(slug__in=options["platform"])

        totals = {"updated": 0, "failed": 0}
        for platform in platforms:
            result = update_platform_metadata(platform)
            if result.get("error"):
                self.stderr.write(
                    f"{platform.name}: {result['error']}"
                )
                continue
            totals["updated"] += result["updated"]
            totals["failed"] += result["failed"]
            self.stdout.write(
                f"{platform.name}: {result['updated']} updated, "
                f"{result['failed']} failed."
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {totals['updated']} updated, "
                f"{totals['failed']} failed."
            )
        )
