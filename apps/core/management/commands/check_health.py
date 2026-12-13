"""Run the configured system health checks once."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.health import ALERT_TYPES, run_health_checks
from apps.core.models import HealthStatus


class Command(BaseCommand):
    help = "Run all system health checks and send transition alerts."

    def add_arguments(self, parser):
        parser.add_argument(
            "--fail-on-error",
            action="store_true",
            help="Exit with an error when any check reports an error.",
        )

    def handle(self, *args, **options):
        result = run_health_checks()
        if not result["enabled"]:
            self.stdout.write("Health checks are disabled.")
            return

        errors = 0
        for check in result["results"]:
            label = ALERT_TYPES.get(check["check"], check["check"])
            status = check["status"].upper()
            if check["status"] == HealthStatus.Status.ERROR:
                errors += 1
            self.stdout.write(f"[{status}] {label}: {check['message']}")
        self.stdout.write(
            f"{result['notifications']} notification(s) sent."
        )
        if options["fail_on_error"] and errors:
            raise SystemExit(1)
