from django.core.management.base import BaseCommand, CommandError

from apps.dats.mame_sets import normalize_set_layout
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
                "puredos",
                "tdc",
            ],
            help="Source label stored with the imported DAT.",
        )
        parser.add_argument(
            "--mame-version",
            dest="mame_version",
            help=(
                "MAME version to pin (defaults to the version in the DAT). "
                "Useful for a local XML generated with `mame -listxml`."
            ),
        )
        parser.add_argument(
            "--set-layout",
            dest="set_layout",
            choices=["non-merged", "split", "merged"],
            help="MAME set layout to store on an Arcade platform.",
        )

    def handle(self, *args, **options):
        try:
            platform = Platform.objects.get(slug=options["platform"])
        except Platform.DoesNotExist as exc:
            raise CommandError(
                f"Unknown platform slug: {options['platform']}"
            ) from exc

        if options.get("set_layout"):
            try:
                normalize_set_layout(options["set_layout"])
            except ValueError as exc:
                raise CommandError(str(exc)) from exc
        result = import_dat_file(
            platform,
            options["file"],
            source=options["source"],
            clone_list_path=options.get("clone_list"),
            version=options.get("mame_version") or "",
        )
        update_fields = []
        if options.get("set_layout") and platform.slug == "arcade":
            platform.set_layout = options["set_layout"]
            update_fields.append("set_layout")
        if options.get("mame_version") and platform.slug == "arcade":
            from apps.dats.mame_source import normalize_mame_version

            platform.mame_version = normalize_mame_version(options["mame_version"])
            if "mame_version" not in update_fields:
                update_fields.append("mame_version")
        if update_fields:
            platform.save(update_fields=update_fields)
        self.stdout.write(
            self.style.SUCCESS(
                f"{result['platform']}: imported {result['entries']} entries "
                f"({result['name']} {result['version']})."
            )
        )
