from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.models import BackgroundJob, Notification
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform

CACHE_SETTINGS = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "performance-default",
    },
    "catalogue": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "performance-catalogue",
    },
    "live": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "performance-live",
    },
}


@override_settings(CACHES=CACHE_SETTINGS)
class QueryCountRegressionTests(TestCase):
    """Guard the query-count improvements made for large libraries."""

    def setUp(self):
        for alias in ("default", "catalogue", "live"):
            caches[alias].clear()
        self.user = get_user_model().objects.create_user(
            username="query-user", password="secret", is_staff=True
        )
        self.client.force_login(self.user)

    def _platform(self, name, sort_order=100):
        return Platform.objects.create(
            name=name, sort_order=sort_order, managed=True
        )

    def test_games_page_reuses_cached_platform_counts(self):
        platforms = [self._platform(f"Perf platform {index}", index) for index in range(4)]
        for platform in platforms:
            for index in range(5):
                Game.objects.create(
                    title=f"{platform.name} game {index}",
                    platform=platform,
                    status=Game.Status.MISSING,
                )

        self.client.get(reverse("games:list"))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("games:list"))

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 15)

    def test_platform_page_reuses_cached_alphabet(self):
        platform = self._platform("Perf alphabet")
        for index in range(40):
            Game.objects.create(
                title=f"{'ABCDEFGHIJ'[index % 10]}lphabet game {index}",
                platform=platform,
                status=Game.Status.MISSING,
            )
        url = reverse("games:platform", args=[platform.pk])

        self.client.get(url)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 15)

    def test_unmatched_file_page_does_not_scale_queries_per_row(self):
        platform = self._platform("Perf unmatched")
        root = RootFolder.objects.create(
            path="/tmp/preservarr-performance-unmatched", platform=platform
        )
        for index in range(25):
            GameFile.objects.create(
                root=root,
                relative_path=f"Unmatched {index}.rom",
                file_name=f"Unmatched {index}.rom",
            )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("library:unmatched"))

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 18)

    def test_dashboard_revision_skips_stats_and_panel_rendering(self):
        platform = self._platform("Perf dashboard")
        Game.objects.create(title="Perf dashboard game", platform=platform)
        Notification.objects.create(user=self.user, title="Perf notification")

        first = self.client.get(
            reverse("core:live_stats"), {"dashboard": "1"}
        ).json()
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(
                reverse("core:live_stats"),
                {"dashboard": "1", "revision": first["revision"]},
            )

        payload = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("dashboard", payload)
        self.assertLessEqual(len(queries), 8)

    def test_notification_poll_has_a_bounded_number_of_queries(self):
        Notification.objects.create(user=self.user, title="One")
        Notification.objects.create(user=self.user, title="Two")

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("core:notifications_poll"))

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 10)

    def test_history_page_does_not_scale_queries_per_row(self):
        platform = self._platform("Perf history")
        for index in range(25):
            game = Game.objects.create(
                title=f"History game {index}", platform=platform
            )
            HistoryEvent.objects.create(
                event_type=HistoryEvent.EventType.IMPORTED,
                game=game,
                user=self.user,
                message=f"Imported game {index}",
            )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("history:list"))

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 20)

    def test_queue_page_does_not_scale_queries_per_row(self):
        platform = self._platform("Perf queue")
        client = DownloadClient.objects.create(
            name="Perf queue client", host="localhost", port=8080
        )
        for index in range(25):
            game = Game.objects.create(
                title=f"Queue game {index}", platform=platform
            )
            DownloadItem.objects.create(
                client=client,
                game=game,
                title=f"Queue release {index}",
                status=DownloadItem.Status.QUEUED,
            )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("downloads:queue"))

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 15)

    def test_file_page_does_not_scale_queries_per_row(self):
        platform = self._platform("Perf files")
        root = RootFolder.objects.create(
            path="/tmp/preservarr-performance-files", platform=platform
        )
        for index in range(25):
            game = Game.objects.create(
                title=f"File game {index}", platform=platform
            )
            GameFile.objects.create(
                root=root,
                game=game,
                relative_path=f"File game {index}.rom",
                file_name=f"File game {index}.rom",
            )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("library:files"))

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 20)

    def test_dashboard_aggregates_use_a_fixed_number_of_queries(self):
        from apps.core.views import _compute_dashboard_statistics

        platform = self._platform("Perf dashboard stats")
        for index in range(10):
            Game.objects.create(
                title=f"Stats game {index}",
                platform=platform,
                status=(
                    Game.Status.OWNED if index % 2 else Game.Status.MISSING
                ),
            )
        root = RootFolder.objects.create(
            path="/tmp/preservarr-performance-stats", platform=platform
        )
        GameFile.objects.create(
            root=root,
            relative_path="stats.rom",
            file_name="stats.rom",
            size_bytes=10,
        )

        with CaptureQueriesContext(connection) as queries:
            stats = _compute_dashboard_statistics()

        self.assertEqual(stats["game_count"], 10)
        self.assertEqual(stats["file_count"], 1)
        self.assertLessEqual(len(queries), 3)

    def test_dashboard_statistics_are_cached_by_catalogue_revision(self):
        from apps.core.views import dashboard_statistics

        platform = self._platform("Perf dashboard cache")
        Game.objects.create(title="Cached game", platform=platform)
        first = dashboard_statistics()

        with CaptureQueriesContext(connection) as queries:
            second = dashboard_statistics()

        self.assertEqual(first, second)
        self.assertEqual(len(queries), 0)


class HeavyJobSchedulingTests(TestCase):
    """Heavy background jobs must not occupy every queue worker."""

    def _job(self, kind, status=BackgroundJob.Status.QUEUED):
        return BackgroundJob.objects.create(kind=kind, status=status)

    def test_quick_job_is_claimed_while_a_heavy_job_is_running(self):
        from apps.core.tasks import _claim_next_job

        self._job(BackgroundJob.Kind.SCAN, BackgroundJob.Status.RUNNING)
        heavy = self._job(BackgroundJob.Kind.IMPORT)
        quick = self._job(BackgroundJob.Kind.COVERS)

        self.assertEqual(_claim_next_job(), quick.pk)
        heavy.refresh_from_db()
        self.assertEqual(heavy.status, BackgroundJob.Status.QUEUED)

    def test_heavy_job_is_claimed_when_no_heavy_job_is_running(self):
        from apps.core.tasks import _claim_next_job

        heavy = self._job(BackgroundJob.Kind.SCAN)

        self.assertEqual(_claim_next_job(), heavy.pk)

    @override_settings(PRESERVARR_HEAVY_WORKERS=0)
    def test_heavy_jobs_can_be_disabled(self):
        from apps.core.tasks import _claim_next_job

        self._job(BackgroundJob.Kind.SCAN)

        self.assertIsNone(_claim_next_job())


class JobMetricsTests(TestCase):
    def test_finalize_records_duration_and_processed_files(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.core.tasks import _finalize_job_metrics

        now = timezone.now()
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.SUCCESS,
            started_at=now - timedelta(seconds=2),
            finished_at=now,
            data={"checked": 12},
        )

        _finalize_job_metrics(job.pk)

        job.refresh_from_db()
        self.assertGreaterEqual(job.duration_ms, 2000)
        self.assertEqual(job.processed_files, 12)
        self.assertEqual(job.processed_bytes, 0)

    def test_finalize_records_backup_size_and_file_count(self):
        from django.utils import timezone

        from apps.core.tasks import _finalize_job_metrics

        now = timezone.now()
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.BACKUP,
            status=BackgroundJob.Status.SUCCESS,
            started_at=now,
            finished_at=now,
            data={
                "backup": {
                    "size": 4096,
                    "files": {
                        "media": {"files": 2},
                        "dats": {"files": 3},
                    },
                }
            },
        )

        _finalize_job_metrics(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.processed_files, 5)
        self.assertEqual(job.processed_bytes, 4096)
