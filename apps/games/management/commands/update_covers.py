from django.core.management.base import BaseCommand

from apps.games.covers import update_platform_covers
from apps.platforms.models import Platform


class Command(BaseCommand):
    help = "Fetch missing cover art for managed platforms from Libretro thumbnails."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            action="append",
            help="Only update this platform slug (repeatable).",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            help="Also refresh games that already have a cover URL.",
        )

    def handle(self, *args, **options):
        platforms = Platform.objects.filter(managed=True).order_by("sort_order")
        if options["platform"]:
            platforms = platforms.filter(slug__in=options["platform"])

        if not platforms.exists():
            self.stderr.write("No managed platforms to update.")
            return

        total = 0
        for platform in platforms:
            result = update_platform_covers(
                platform, only_missing=not options["all"]
            )
            if result["error"] == "unsupported":
                self.stdout.write(f"{platform.name}: no cover source available.")
                continue
            if result["error"]:
                self.stderr.write(f"{platform.name}: {result['error']}")
                continue
            total += result["updated"]
            self.stdout.write(
                f"{platform.name}: {result['updated']} updated "
                f"({result['checked']} checked)."
            )

        self.stdout.write(self.style.SUCCESS(f"Done. {total} covers updated."))
