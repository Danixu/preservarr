from django.core.management.base import BaseCommand

from apps.downloadclients.sync import sync_all


class Command(BaseCommand):
    help = "Poll qBittorrent and import completed downloads into the library."

    def handle(self, *args, **options):
        result = sync_all()
        self.stdout.write(
            f"Tracked {result['tracked']} items: "
            f"{result['updated']} updated, {result['imported']} imported, "
            f"{result['failed']} failed."
        )
        for error in result.get("errors", []):
            self.stderr.write(error)
