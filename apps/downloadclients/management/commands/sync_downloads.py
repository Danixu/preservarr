from django.conf import settings
from django.core.management.base import BaseCommand

from apps.downloadclients.sync import sync_all


class Command(BaseCommand):
    help = "Poll qBittorrent and import completed downloads into the library."

    def handle(self, *args, **options):
        result = sync_all()
        errors = result.get("errors", [])
        changed = any(
            result.get(key) for key in ("updated", "imported", "failed")
        )
        # The background worker stays quiet unless something happened.
        if settings.DEBUG or changed or errors:
            self.stdout.write(
                f"Tracked {result['tracked']} items: "
                f"{result['updated']} updated, "
                f"{result['imported']} imported, "
                f"{result['failed']} failed."
            )
        for error in errors:
            self.stderr.write(error)
