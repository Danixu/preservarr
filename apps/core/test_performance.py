from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.models import Notification
from apps.games.models import Game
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
