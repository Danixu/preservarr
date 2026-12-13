import io
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import MetricSnapshot
from apps.core.snapshots import (
    metric_history,
    prometheus_payload,
    prune_snapshots,
    record_snapshot,
)
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


class MetricSnapshotTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.create(
            name="Snapshot Platform",
            slug="snapshot-platform",
            managed=True,
        )
        root = RootFolder.objects.create(path="/tmp/snapshot")
        game = Game.objects.create(
            title="Snapshot Game",
            platform=self.platform,
            status=Game.Status.OWNED,
        )
        GameFile.objects.create(
            root=root,
            game=game,
            relative_path="Snapshot Game.iso",
            file_name="Snapshot Game.iso",
            extension=".iso",
            size_bytes=1024,
        )

    def test_record_snapshot_stores_aggregates(self):
        snapshot = record_snapshot()

        self.assertEqual(snapshot.file_count, 1)
        self.assertEqual(snapshot.library_bytes, 1024)
        self.assertEqual(snapshot.game_counts[Game.Status.OWNED], 1)
        self.assertEqual(snapshot.platform_stats[str(self.platform.pk)]["files"], 1)

    def test_same_day_updates_the_existing_snapshot(self):
        first = record_snapshot()
        Game.objects.create(
            title="Another Game",
            platform=self.platform,
            status=Game.Status.MISSING,
        )
        second = record_snapshot()

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(MetricSnapshot.objects.count(), 1)
        self.assertEqual(
            second.game_counts[Game.Status.MISSING], 1
        )

    def test_downloads_and_job_durations_are_recorded(self):
        client = DownloadClient.objects.create(name="Snapshot client")
        DownloadItem.objects.create(
            client=client,
            title="Completed",
            status=DownloadItem.Status.COMPLETED,
        )
        snapshot = record_snapshot()

        self.assertEqual(snapshot.download_counts["completed"], 1)
        self.assertEqual(snapshot.download_counts["completed_period"], 1)

    def test_history_returns_percentages(self):
        record_snapshot()
        MetricSnapshot.objects.create(
            date=date.today() - timedelta(days=2),
            file_count=2,
            library_bytes=2048,
            game_counts={Game.Status.OWNED: 2},
        )

        rows = metric_history()

        self.assertEqual(len(rows), 2)
        self.assertEqual(max(row["file_percent"] for row in rows), 100.0)

    def test_old_snapshots_are_pruned(self):
        MetricSnapshot.objects.create(
            date=date.today() - timedelta(days=800),
        )
        with override_settings(PRESERVARR_METRICS_RETENTION_DAYS=30):
            prune_snapshots()

        self.assertEqual(MetricSnapshot.objects.count(), 0)

    def test_management_command_records_a_snapshot(self):
        output = io.StringIO()

        call_command("snapshot_metrics", stdout=output)

        self.assertIn("Metrics snapshot saved", output.getvalue())
        self.assertEqual(MetricSnapshot.objects.count(), 1)


class PrometheusTests(TestCase):
    @override_settings(PRESERVARR_PROMETHEUS_ENABLED=False)
    def test_endpoint_is_404_when_disabled(self):
        response = self.client.get(reverse("core:prometheus_metrics"))

        self.assertEqual(response.status_code, 404)

    @override_settings(PRESERVARR_PROMETHEUS_ENABLED=True)
    def test_endpoint_exports_metrics_when_enabled(self):
        Platform.objects.create(
            name="Prometheus Platform", slug="prometheus-platform"
        )

        response = self.client.get(reverse("core:prometheus_metrics"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("preservarr_build_info", response.content.decode())
        self.assertIn("preservarr_files", response.content.decode())

    @override_settings(
        PRESERVARR_PROMETHEUS_ENABLED=True,
        PRESERVARR_PROMETHEUS_TOKEN="secret-token",
    )
    def test_token_is_required_when_configured(self):
        denied = self.client.get(reverse("core:prometheus_metrics"))
        allowed = self.client.get(
            reverse("core:prometheus_metrics"),
            HTTP_AUTHORIZATION="Bearer secret-token",
        )

        self.assertEqual(denied.status_code, 401)
        self.assertEqual(allowed.status_code, 200)

    def test_payload_does_not_depend_on_database_backend(self):
        payload = prometheus_payload()

        self.assertIn("# TYPE preservarr_games_total gauge", payload)
        self.assertIn("# TYPE preservarr_health_status gauge", payload)


class MetricsHistoryViewTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="metrics-history-admin",
            password="secret",
            is_staff=True,
        )

    def test_metrics_page_shows_history_and_snapshot_action(self):
        record_snapshot()
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:metrics"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Library history")
        self.assertContains(response, "Snapshot now")
        self.assertContains(response, "Prometheus export")

    def test_metrics_history_period_can_be_changed(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:metrics"), {"days": "7"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["history_days"], 7)
        self.assertContains(response, "Last 7 days")

    def test_snapshot_button_records_a_snapshot(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("core:metrics_snapshot"))

        self.assertRedirects(response, reverse("core:metrics"))
        self.assertEqual(MetricSnapshot.objects.count(), 1)
