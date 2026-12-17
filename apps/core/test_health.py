import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.health import (
    check_database,
    check_disk_space,
    check_download_clients,
    check_indexers,
    check_job_failures,
    check_metadata_provider,
    check_stale_dats,
    record_results,
    run_health_checks,
)
from apps.core.models import (
    BackgroundJob,
    HealthStatus,
    Notification,
    Webhook,
    WebhookDelivery,
)
from apps.core.webhooks import queue_notification_deliveries
from apps.dats.models import DatFile
from apps.downloadclients.models import DownloadClient
from apps.indexers.models import Indexer
from apps.platforms.models import Platform


class HealthCheckTests(TestCase):
    def test_disk_check_warns_below_the_threshold(self):
        usage = SimpleNamespace(
            total=100 * 1024**3,
            used=99 * 1024**3,
            free=1 * 1024**3,
        )
        with patch(
            "apps.core.health.shutil.disk_usage", return_value=usage
        ):
            result = check_disk_space()

        self.assertEqual(result["status"], HealthStatus.Status.WARNING)
        self.assertIn("storage location", result["message"])

    def test_disk_check_accepts_plenty_of_space(self):
        usage = SimpleNamespace(
            total=100 * 1024**3,
            used=10 * 1024**3,
            free=90 * 1024**3,
        )
        with patch(
            "apps.core.health.shutil.disk_usage", return_value=usage
        ):
            result = check_disk_space()

        self.assertEqual(result["status"], HealthStatus.Status.OK)

    def test_job_failures_trigger_an_alert(self):
        for index in range(3):
            BackgroundJob.objects.create(
                kind=BackgroundJob.Kind.SCAN,
                status=BackgroundJob.Status.ERROR,
                message=f"failure {index}",
            )

        result = check_job_failures()

        self.assertEqual(result["status"], HealthStatus.Status.WARNING)
        self.assertIn("3 background jobs", result["message"])
        self.assertIsInstance(result["details"]["jobs"][0]["created_at"], str)

    def test_stale_dat_files_trigger_an_alert(self):
        platform = Platform.objects.create(
            name="Health Test", slug="health-test", managed=True
        )
        DatFile.objects.create(
            platform=platform,
            checked_at=timezone.now() - timedelta(days=30),
        )

        result = check_stale_dats()

        self.assertEqual(result["status"], HealthStatus.Status.WARNING)
        self.assertIn("Health Test", str(result["details"]))

    def test_download_client_failures_are_reported(self):
        DownloadClient.objects.create(name="Broken client", enabled=True)
        with patch(
            "apps.downloadclients.factory.test_connection",
            side_effect=RuntimeError("connection refused"),
        ):
            result = check_download_clients()

        self.assertEqual(result["status"], HealthStatus.Status.ERROR)
        self.assertIn("Broken client", str(result["details"]))

    def test_metadata_failure_is_reported(self):
        with patch(
            "apps.games.metadata.metadata_provider_configured",
            return_value=True,
        ), patch(
            "apps.games.metadata.test_metadata_provider",
            side_effect=RuntimeError("timeout"),
        ):
            result = check_metadata_provider()

        self.assertEqual(result["status"], HealthStatus.Status.WARNING)
        self.assertIn("timeout", result["message"])

    def test_indexer_failure_is_reported(self):
        Indexer.objects.create(
            name="Broken indexer",
            implementation=Indexer.Implementation.HTML,
            base_url="https://example.invalid",
            enabled=True,
        )
        with patch(
            "apps.core.health.urlopen", side_effect=URLError("unreachable")
        ):
            result = check_indexers()

        self.assertEqual(result["status"], HealthStatus.Status.ERROR)
        self.assertIn("Broken indexer", str(result["details"]))

    @override_settings(PRESERVARR_HEALTH_DB_SLOW_MS=1000)
    def test_slow_database_query_is_reported(self):
        with patch(
            "apps.core.health.time.monotonic", side_effect=[0.0, 2.0]
        ):
            result = check_database()

        self.assertEqual(result["status"], HealthStatus.Status.WARNING)
        self.assertIn("ms", result["message"])

    def test_run_health_checks_persists_every_check(self):
        outcome = run_health_checks()

        self.assertTrue(outcome["enabled"])
        self.assertEqual(len(outcome["results"]), 7)
        self.assertEqual(HealthStatus.objects.count(), 7)

    def test_management_command_runs_checks(self):
        import io

        from django.core.management import call_command

        output = io.StringIO()
        call_command("check_health", stdout=output)

        self.assertIn("notification(s) sent", output.getvalue())


class HealthNotificationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="health-admin", password="secret", is_staff=True
        )

    def test_alerts_are_sent_once_and_recovery_is_notified(self):
        warning = {
            "check": "disk",
            "status": HealthStatus.Status.WARNING,
            "message": "Low space",
            "details": {},
        }
        self.assertEqual(record_results([warning]), 1)
        self.assertEqual(record_results([warning]), 0)
        self.assertEqual(
            Notification.objects.filter(category="disk").count(), 1
        )

        recovered = {
            "check": "disk",
            "status": HealthStatus.Status.OK,
            "message": "Enough space",
            "details": {},
        }
        self.assertEqual(record_results([recovered]), 1)
        notifications = Notification.objects.filter(category="disk")
        self.assertEqual(notifications.count(), 2)
        self.assertEqual(
            notifications.order_by("-created_at").first().level,
            Notification.Level.SUCCESS,
        )

    def test_webhooks_can_filter_health_alert_types(self):
        all_alerts = Webhook.objects.create(
            name="All alerts", url="https://example.com/all"
        )
        disk_only = Webhook.objects.create(
            name="Disk only",
            url="https://example.com/disk",
            alert_types=["disk"],
        )
        jobs_only = Webhook.objects.create(
            name="Jobs only",
            url="https://example.com/jobs",
            alert_types=["jobs"],
        )
        notification = Notification.objects.create(
            user=self.user,
            title="Low disk",
            category="disk",
        )

        count = queue_notification_deliveries(notification)

        self.assertEqual(count, 2)
        recipients = {
            delivery.webhook
            for delivery in WebhookDelivery.objects.select_related("webhook")
        }
        self.assertIn(all_alerts, recipients)
        self.assertIn(disk_only, recipients)
        self.assertNotIn(jobs_only, recipients)

    def test_webhook_form_saves_selected_alert_types(self):
        from apps.core.forms import WebhookForm

        form = WebhookForm(
            data={
                "name": "Filtered",
                "kind": Webhook.Kind.GENERIC,
                "url": "https://example.com/filtered",
                "min_level": Notification.Level.INFO,
                "alert_types": ["disk", "jobs"],
                "enabled": "on",
            }
        )

        self.assertTrue(form.is_valid(), form.errors)
        webhook = form.save()
        self.assertEqual(webhook.alert_types, ["disk", "jobs"])

    def test_regular_notifications_ignore_the_alert_filter(self):
        webhook = Webhook.objects.create(
            name="Disk only",
            url="https://example.com/disk",
            alert_types=["disk"],
        )
        notification = Notification.objects.create(
            user=self.user,
            title="Import finished",
        )

        self.assertEqual(queue_notification_deliveries(notification), 1)
        self.assertTrue(
            WebhookDelivery.objects.filter(webhook=webhook).exists()
        )


@override_settings(
    PRESERVARR_HEALTH_DISK_PERCENT=0,
    PRESERVARR_HEALTH_DISK_GB=0,
)
class HealthViewTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin = user_model.objects.create_user(
            username="health-view-admin",
            password="secret",
            is_staff=True,
        )
        self.editor = user_model.objects.create_user(
            username="health-view-editor", password="secret"
        )

    def test_administrator_can_open_health(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:health_status"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "System checks")
        self.assertContains(response, "Alert thresholds")

    def test_editor_cannot_open_health(self):
        self.client.force_login(self.editor)

        response = self.client.get(reverse("core:health_status"))

        self.assertEqual(response.status_code, 403)

    def test_run_queues_a_health_job(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("core:health_run"))

        self.assertRedirects(response, reverse("core:health_status"))
        job = BackgroundJob.objects.get(kind=BackgroundJob.Kind.HEALTH)
        self.assertEqual(job.user, self.admin)
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)


class HealthProbeTests(TestCase):
    def test_live_probe_is_public(self):
        for path in ("/health/live", "/health/live/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "ok")

    def test_ready_probe_reports_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            with override_settings(DATA_DIR=Path(directory)):
                response = self.client.get("/health/ready/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["checks"]["database"])
        self.assertTrue(payload["checks"]["cache"])
        self.assertTrue(payload["checks"]["data_dir"])

    def test_ready_probe_returns_503_when_not_ready(self):
        with patch(
            "apps.core.health.readiness_status",
            return_value=(False, {"database": False}),
        ):
            response = self.client.get("/health/ready")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "unavailable")
