from django.core.management.base import BaseCommand

from apps.dats.management.commands.import_dat import Command as ImportDatCommand


class Command(BaseCommand):
    """Import a local MAME XML generated with `mame -listxml`.

    Preservarr never runs the MAME executable itself: generate the XML on
    another machine (or manually) and pass it to this command.
    """

    help = (
        "Import a local MAME ListXML (`mame -listxml mame.xml`) into the "
        "Arcade catalogue without running MAME."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            default="arcade",
            help="Platform slug (defaults to arcade).",
        )
        parser.add_argument("--file", required=True, help="Path to the MAME XML/DAT.")
        parser.add_argument(
            "--mame-version",
            dest="mame_version",
            help="MAME version to pin (defaults to the version inside the XML).",
        )
        parser.add_argument(
            "--set-layout",
            dest="set_layout",
            choices=["non-merged", "split", "merged"],
            help="MAME set layout to store on the platform.",
        )

    def handle(self, *args, **options):
        # Delegate to import_dat so the same validation and persistence are
        # used for local XML, uploaded XML and downloaded DATs.
        import_dat = ImportDatCommand()
        import_dat.stdout = self.stdout
        import_dat.stderr = self.stderr
        import_dat.style = self.style
        return import_dat.handle(
            platform=options["platform"],
            file=options["file"],
            source="mame",
            clone_list=None,
            mame_version=options.get("mame_version"),
            set_layout=options.get("set_layout"),
        )
