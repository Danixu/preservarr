from django.core.management.base import BaseCommand, CommandError

from apps.dats.sync import import_dat_file
from apps.platforms.models import Platform


class Command(BaseCommand):
    help = "Import a DAT/P/C XML downloaded manually for a managed platform."

    def add_arguments(self, parser):
        parser.add_argument("--platform", required=True, help="Platform slug.")
        parser.add_argument("--file", required=True, help="Path to the DAT/XML.")
        parser.add_argument(
            "--clone-list",
            help="Optional Retool clone-list JSON with parent/variant groups.",
        )
        parser.add_argument(
            "--source",
            default="manual",
            choices=[
                "manual",
                "no-intro",
                "redump",
                "libretro",
                "mame",
                "tosec",
            ],
            help="Source label stored with the imported DAT.",
        )

    def handle(self, *args, **options):
        try:
            platform = Platform.objects.get(slug=options["platform"])
        except Platform.DoesNotExist as exc:
            raise CommandError(
                f"Unknown platform slug: {options['platform']}"
            ) from exc

        result = import_dat_file(
            platform,
            options["file"],
            source=options["source"],
            clone_list_path=options.get("clone_list"),
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"{result['platform']}: imported {result['entries']} entries "
                f"({result['name']} {result['version']})."
            )
        )
