from django.conf import settings
from django.core.management.base import BaseCommand

from apps.dats.sync import platforms_due_for_sync, sync_platform_dat
from apps.platforms.models import Platform


class Command(BaseCommand):
    help = "Download and cache DAT catalogues for managed platforms."

    def add_arguments(self, parser):
        parser.add_argument(
            "--platform",
            action="append",
            help="Only sync this platform slug (repeatable).",
        )
        parser.add_argument(
            "--due",
            action="store_true",
            help="Only sync platforms whose last check is older than the interval.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Ignore ETag/Last-Modified and download again.",
        )
        parser.add_argument(
            "--no-clones",
            action="store_true",
            help="Do not download the optional parent/clone metadata.",
        )

    def handle(self, *args, **options):
        if options["due"] and not settings.PRESERVARR_DAT_SYNC:
            self.stdout.write("DAT sync is disabled (PRESERVARR_DAT_SYNC=false).")
            return

        if options["due"]:
            platforms = platforms_due_for_sync()
        else:
            platforms = Platform.objects.filter(managed=True).order_by(
                "sort_order", "name"
            )

        if options["platform"]:
            platforms = [p for p in platforms if p.slug in options["platform"]]

        if not platforms:
            self.stdout.write("No managed platforms need a DAT update.")
            return

        counts = {
            "updated": 0,
            "unchanged": 0,
            "unsupported": 0,
            "manual": 0,
            "error": 0,
        }
        for platform in platforms:
            result = sync_platform_dat(
                platform,
                force=options["force"],
                include_clones=not options["no_clones"],
            )
            status = result["status"]
            counts[status] = counts.get(status, 0) + 1
            if status == "updated":
                self.stdout.write(
                    self.style.SUCCESS(
                        f"{result['platform']}: updated "
                        f"({result['entries']} entries)."
                    )
                )
            elif status == "unchanged":
                self.stdout.write(
                    self.style.WARNING(
                        f"{result['platform']}: unchanged "
                        f"({result['entries']} entries)."
                    )
                )
            elif status == "unsupported":
                self.stdout.write(f"{result['platform']}: no DAT source available.")
            elif status == "manual":
                self.stdout.write(
                    f"{result['platform']}: manual import kept "
                    "(use --force to replace it)."
                )
            else:
                self.stderr.write(
                    f"{result['platform']}: {result['error'] or status}."
                )

        self.stdout.write(
            "Done. "
            f"{counts.get('updated', 0)} updated, "
            f"{counts.get('unchanged', 0)} unchanged, "
            f"{counts.get('unsupported', 0)} unsupported, "
            f"{counts.get('manual', 0)} manual, "
            f"{counts.get('error', 0)} errors."
        )
