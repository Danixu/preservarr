"""Run a full library integrity scan from the command line."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.core.models import IntegrityScan
from apps.library.integrity import IntegrityError, run_integrity_scan


class Command(BaseCommand):
    help = (
        "Verify every indexed library file against its DAT and report "
        "corrupt, duplicate, misnamed, unexpected or missing files."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--new",
            action="store_true",
            help="Start a new scan instead of resuming an unfinished one.",
        )

    def handle(self, *args, **options):
        scan = None
        if not options["new"]:
            scan = (
                IntegrityScan.objects.filter(
                    status__in=[
                        IntegrityScan.Status.QUEUED,
                        IntegrityScan.Status.RUNNING,
                        IntegrityScan.Status.FAILED,
                    ]
                )
                .order_by("-started_at")
                .first()
            )
        if scan is None:
            scan = IntegrityScan.objects.create()
        self.stdout.write(
            f"Using integrity scan {scan.pk} from {scan.last_file_id}."
        )
        try:
            scan = run_integrity_scan(scan.pk)
        except IntegrityError as exc:
            raise CommandError(str(exc)) from exc
        if scan.status == IntegrityScan.Status.FAILED:
            raise CommandError(scan.message)
        counts = scan.counts or {}
        self.stdout.write(
            self.style.SUCCESS(
                f"{scan.status}: {scan.progress_current} files checked, "
                f"{counts.get('total', 0)} issue(s)."
            )
        )
