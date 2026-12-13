"""Export platform metadata for EmulationStation and RetroArch."""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.library.export import export_all, export_platform
from apps.platforms.models import Platform


class Command(BaseCommand):
    help = "Write gamelist.xml and RetroArch .lpl playlists for managed platforms."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            help="Platform slug. Omit to export every managed platform.",
        )
        parser.add_argument(
            "--output",
            help=(
                "Destination root. Each platform is written to a subfolder. "
                "Omit to write inside each platform library folder."
            ),
        )
        parser.add_argument(
            "--format",
            choices=["emulationstation", "retroarch", "both"],
            default="both",
        )


    def handle(self, *args, **options):
        formats = (
            ("emulationstation", "retroarch")
            if options["format"] == "both"
            else (options["format"],)
        )
        root = Path(options["output"]) if options["output"] else None
        if options["platform"]:
            platform = Platform.objects.managed().filter(
                slug=options["platform"]
            ).first()
            if platform is None:
                raise CommandError("Unknown or unmanaged platform.")
            target = (
                root / platform.folder_name if root is not None else None
            )
            results = [
                export_platform(platform, target, formats=formats)
            ]
        else:
            results = export_all(root, formats=formats)
        for result in results:
            self.stdout.write(
                f"{result['platform']}: {', '.join(result['files'])}"
            )
