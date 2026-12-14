import tempfile
from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core.models import ApiKey, BackgroundJob, Notification
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform


class ApiTests(TestCase):
    def setUp(self):
        self.api_key = ApiKey.objects.create(name="tests", scopes=["admin"])
        self.platform = Platform.objects.create(name="Super Nintendo")
        self.game = Game.objects.create(title="Super Mario World", platform=self.platform)

    def test_requires_api_key(self):
        response = self.client.get("/api/v1/games/")
        self.assertEqual(response.status_code, 401)

    def test_lists_games_with_key(self):
        response = self.client.get(
            "/api/v1/games/", HTTP_X_API_KEY=self.api_key.key
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)

    def test_api_root_and_status(self):
        response = self.client.get("/api/v1/", HTTP_X_API_KEY=self.api_key.key)
        self.assertEqual(response.status_code, 200)
        self.assertIn("games", response.json()["resources"])

        response = self.client.get("/api/v1/status/", HTTP_X_API_KEY=self.api_key.key)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["games"], 1)

    def test_status_is_read_only(self):
        response = self.client.patch(
            f"/api/v1/games/{self.game.pk}/",
            {"status": "owned"},
            content_type="application/json",
            HTTP_X_API_KEY=self.api_key.key,
        )
        self.assertEqual(response.status_code, 200)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.MISSING)

    def test_invalid_key_is_rejected(self):
        response = self.client.get("/api/v1/games/", HTTP_X_API_KEY="wrong")
        self.assertEqual(response.status_code, 401)

    def test_query_string_api_key_is_rejected(self):
        response = self.client.get(
            "/api/v1/games/", {"apikey": self.api_key.key}
        )
        self.assertEqual(response.status_code, 401)

    def test_platforms_are_read_only(self):
        response = self.client.post(
            "/api/v1/platforms/",
            {"name": "Custom console"},
            content_type="application/json",
            HTTP_X_API_KEY=self.api_key.key,
        )
        self.assertEqual(response.status_code, 405)
        self.assertFalse(Platform.objects.filter(name="Custom console").exists())

    def test_read_key_cannot_change_games(self):
        read_key = ApiKey.objects.create(name="read-only", scopes=["read"])
        response = self.client.patch(
            f"/api/v1/games/{self.game.pk}/",
            {"monitored": False},
            content_type="application/json",
            HTTP_X_API_KEY=read_key.key,
        )
        self.assertEqual(response.status_code, 403)
        self.game.refresh_from_db()
        self.assertTrue(self.game.monitored)

    def test_write_key_cannot_manage_settings(self):
        write_key = ApiKey.objects.create(name="writer", scopes=["write"])
        response = self.client.get(
            "/api/v1/settings/", HTTP_X_API_KEY=write_key.key
        )
        self.assertEqual(response.status_code, 403)

    def test_expired_key_is_rejected(self):
        expired = ApiKey.objects.create(
            name="expired",
            scopes=["admin"],
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        response = self.client.get(
            "/api/v1/games/", HTTP_X_API_KEY=expired.key
        )
        self.assertEqual(response.status_code, 401)

    def test_secrets_are_not_exposed(self):
        from apps.core.models import AppSetting

        app_settings = AppSetting.get_solo()
        app_settings.thegamesdb_api_key = "super-secret"
        app_settings.save(update_fields=["thegamesdb_api_key"])
        response = self.client.get(
            "/api/v1/settings/", HTTP_X_API_KEY=self.api_key.key
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("thegamesdb_api_key", response.json())

    def test_api_key_secret_is_not_listed(self):
        response = self.client.get(
            "/api/v1/apikeys/", HTTP_X_API_KEY=self.api_key.key
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["results"][0]
        self.assertNotIn("key", data)
        self.assertIn("masked_key", data)
        self.assertNotIn(self.api_key.key, str(data))

    def test_api_key_usage_metadata_is_recorded(self):
        response = self.client.get(
            "/api/v1/status/",
            HTTP_X_API_KEY=self.api_key.key,
            HTTP_ORIGIN="https://script.example",
        )

        self.assertEqual(response.status_code, 200)
        self.api_key.refresh_from_db()
        self.assertIsNotNone(self.api_key.last_used_at)
        self.assertEqual(self.api_key.last_used_ip, "127.0.0.1")
        self.assertEqual(
            self.api_key.last_used_origin, "https://script.example"
        )

    def test_schema_and_docs_are_available(self):
        schema = self.client.get("/api/v1/schema/")
        docs = self.client.get("/api/v1/docs/")

        self.assertEqual(schema.status_code, 200)
        self.assertEqual(docs.status_code, 200)
        self.assertIn("openapi", schema.content.decode())

    def test_scan_action_queues_jobs_and_emits_api_event(self):
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])

        response = self.client.post(
            "/api/v1/actions/scan/",
            {"platform": self.platform.pk},
            content_type="application/json",
            HTTP_X_API_KEY=self.api_key.key,
        )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.SCAN, platform=self.platform
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(category="api").exists()
        )

    def test_import_action_queues_a_job(self):
        with tempfile.TemporaryDirectory() as directory:
            response = self.client.post(
                "/api/v1/actions/import/",
                {"path": directory, "dry_run": True},
                content_type="application/json",
                HTTP_X_API_KEY=self.api_key.key,
            )

        self.assertEqual(response.status_code, 202)
        job = BackgroundJob.objects.get(kind=BackgroundJob.Kind.IMPORT)
        self.assertTrue(job.data["dry_run"])

    def test_read_key_cannot_run_actions(self):
        read_key = ApiKey.objects.create(name="action-read", scopes=["read"])

        response = self.client.post(
            "/api/v1/actions/scan/",
            {},
            content_type="application/json",
            HTTP_X_API_KEY=read_key.key,
        )

        self.assertEqual(response.status_code, 403)

    def test_games_can_be_filtered_by_crc(self):
        root = RootFolder.objects.create(
            path="/tmp/preservarr-api-crc", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="game.sfc",
            file_name="game.sfc",
            crc32="ABCDEF12",
        )

        response = self.client.get(
            "/api/v1/games/?crc=ABCDEF12",
            HTTP_X_API_KEY=self.api_key.key,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)


class ApiQueryCountTests(TestCase):
    """Keep API list endpoints free of per-row relationship queries."""

    def setUp(self):
        self.api_key = ApiKey.objects.create(
            name="query-count", scopes=["admin"]
        )
        self.platform = Platform.objects.create(name="Query SNES")
        self.root = RootFolder.objects.create(
            path="/tmp/preservarr-api-query", platform=self.platform
        )
        self.client_obj = DownloadClient.objects.create(
            name="Query client", host="localhost", port=8080
        )

    def _assert_bounded(self, url, maximum):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url, HTTP_X_API_KEY=self.api_key.key)
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), maximum, url)

    def test_game_list_does_not_query_each_platform(self):
        for index in range(20):
            Game.objects.create(
                title=f"Query game {index}", platform=self.platform
            )

        self._assert_bounded("/api/v1/games/", 10)

    def test_file_list_does_not_query_each_game_or_root(self):
        for index in range(20):
            game = Game.objects.create(
                title=f"File game {index}", platform=self.platform
            )
            GameFile.objects.create(
                root=self.root,
                game=game,
                relative_path=f"File {index}.sfc",
                file_name=f"File {index}.sfc",
            )

        self._assert_bounded("/api/v1/files/", 10)

    def test_history_list_does_not_query_each_game(self):
        for index in range(20):
            game = Game.objects.create(
                title=f"History game {index}", platform=self.platform
            )
            HistoryEvent.objects.create(
                event_type=HistoryEvent.EventType.IMPORTED,
                message=f"Imported {index}",
                game=game,
            )

        self._assert_bounded("/api/v1/history/", 10)

    def test_download_queue_does_not_query_each_client_or_game(self):
        for index in range(20):
            game = Game.objects.create(
                title=f"Queue game {index}", platform=self.platform
            )
            DownloadItem.objects.create(
                client=self.client_obj,
                game=game,
                title=f"Queue item {index}",
            )

        self._assert_bounded("/api/v1/downloadqueue/", 10)

    def test_scan_list_does_not_query_each_root(self):
        for index in range(20):
            LibraryScan.objects.create(
                root=self.root,
                status=LibraryScan.Status.COMPLETED,
                message=f"Scan {index}",
            )

        self._assert_bounded("/api/v1/scans/", 10)
