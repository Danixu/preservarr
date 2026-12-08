from django.core.management.base import BaseCommand

from apps.library.models import RootFolder
from apps.library.services import scan_root, sync_platform_roots


class Command(BaseCommand):
    help = "Scan the destination folders of managed platforms and index ROM files."

    def add_arguments(self, parser):
        parser.add_argument(
            "--root",
            action="append",
            type=int,
            help="Only scan the root folder with this ID (repeatable).",
        )
        parser.add_argument(
            "--no-hash",
            action="store_true",
            help="Skip CRC32 checksum calculation.",
        )
        parser.add_argument(
            "--no-covers",
            action="store_true",
            help="Do not look up cover art for matched games.",
        )

    def handle(self, *args, **options):
        sync_platform_roots()
        roots = RootFolder.objects.filter(platform__managed=True)
        if options["root"]:
            roots = roots.filter(pk__in=options["root"])

        if not roots.exists():
            self.stderr.write("No managed platforms with a destination folder.")
            return

        for root in roots:
            self.stdout.write(f"Scanning {root.path}…")
            scan = scan_root(
                root,
                compute_hashes=not options["no_hash"],
                fetch_covers=not options["no_covers"],
            )
            style = self.style.SUCCESS if scan.status == "completed" else self.style.ERROR
            self.stdout.write(style(f"  {scan.get_status_display()}: {scan.message}"))
