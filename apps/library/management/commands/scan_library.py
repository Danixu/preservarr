from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.library.models import LibraryScan, RootFolder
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
        parser.add_argument(
            "--full",
            action="store_true",
            help=(
                "Re-verify every indexed file instead of only new or changed "
                "files."
            ),
        )
        parser.add_argument(
            "--due",
            action="store_true",
            help="Only scan roots without a completed scan in the last interval.",
        )

    def handle(self, *args, **options):
        sync_platform_roots()
        roots = RootFolder.objects.filter(platform__managed=True)
        if options["root"]:
            roots = roots.filter(pk__in=options["root"])

        if options["due"] and not settings.PRESERVARR_LIBRARY_SCAN:
            self.stdout.write("Library scan is disabled (PRESERVARR_LIBRARY_SCAN=false).")
            return

        if not roots.exists():
            self.stderr.write("No managed platforms with a destination folder.")
            return

        if options["due"]:
            cutoff = timezone.now() - timedelta(
                hours=settings.PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS
            )
            roots = [
                root
                for root in roots
                if not LibraryScan.objects.filter(
                    root=root,
                    status=LibraryScan.Status.COMPLETED,
                    finished_at__gte=cutoff,
                ).exists()
            ]
            if not roots:
                self.stdout.write("Every library folder was scanned recently.")
                return

        for root in roots:
            self.stdout.write(f"Scanning {root.path}…")
            scan = scan_root(
                root,
                compute_hashes=not options["no_hash"],
                fetch_covers=not options["no_covers"],
                full=options["full"],
            )
            style = self.style.SUCCESS if scan.status == "completed" else self.style.ERROR
            self.stdout.write(style(f"  {scan.get_status_display()}: {scan.message}"))
