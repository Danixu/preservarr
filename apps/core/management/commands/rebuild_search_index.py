from django.core.management.base import BaseCommand

from apps.core.search import rebuild_search_index


class Command(BaseCommand):
    help = "Rebuild the full-text search index from games and library files."

    def handle(self, *args, **options):
        count = rebuild_search_index()
        self.stdout.write(
            self.style.SUCCESS(f"Search index rebuilt: {count} documents.")
        )
