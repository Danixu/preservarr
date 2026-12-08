from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.core.models import AppSetting, BackgroundJob, Notification
from apps.games import metadata
from apps.games.models import Game
from apps.platforms.models import Platform

PAYLOAD = {
    "noms": [
        {"region": "us", "text": "Super Mario World"},
    ],
    "synopsis": [
        {"langue": "en", "text": "English synopsis."},
        {"langue": "es", "text": "Sinopsis en español."},
    ],
    "developpeur": {"text": "Nintendo EAD"},
    "editeur": {"text": "Nintendo"},
    "genres": [
        {
            "noms": [
                {"langue": "en", "text": "Platform"},
                {"langue": "es", "text": "Plataformas"},
            ]
        }
    ],
    "dates": [
        {"region": "us", "text": "1990-11-21"},
        {"region": "jp", "text": "1990-11-21"},
    ],
}


class MetadataParsingTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World",
            platform=self.platform,
            region=Game.Region.USA,
        )

    def test_extract_metadata_uses_selected_language(self):
        result = metadata.extract_metadata(self.game, PAYLOAD, "es")

        self.assertEqual(result["description"], "Sinopsis en español.")
        self.assertEqual(result["genre"], "Plataformas")
        self.assertEqual(result["developer"], "Nintendo EAD")
        self.assertEqual(result["publisher"], "Nintendo")
        self.assertEqual(result["release_year"], 1990)

    def test_extract_metadata_falls_back_to_english(self):
        result = metadata.extract_metadata(self.game, PAYLOAD, "ja")

        self.assertEqual(result["description"], "English synopsis.")
        self.assertEqual(result["genre"], "Platform")

    @patch("apps.games.metadata._fetch_payload", return_value=PAYLOAD)
    def test_update_game_metadata_saves_fields_once(self, fetch):
        self.assertTrue(
            metadata.update_game_metadata(self.game, "1", "es")
        )
        self.game.refresh_from_db()
        self.assertEqual(self.game.description, "Sinopsis en español.")
        self.assertEqual(self.game.genre, "Plataformas")

        self.assertFalse(
            metadata.update_game_metadata(self.game, "1", "es")
        )
        fetch.assert_called()

    def test_missing_remote_values_do_not_erase_local_metadata(self):
        self.game.description = "Manual description"
        self.game.save(update_fields=["description"])

        with patch("apps.games.metadata._fetch_payload", return_value={}):
            self.assertFalse(
                metadata.update_game_metadata(self.game, "1", "es")
            )

        self.game.refresh_from_db()
        self.assertEqual(self.game.description, "Manual description")


class MetadataPlatformTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.get(slug="snes")
        self.games = [
            Game.objects.create(
                title="Super Mario World", platform=self.platform
            ),
            Game.objects.create(title="Chrono Trigger", platform=self.platform),
        ]
        settings = AppSetting.get_solo()
        settings.screenscraper_devid = "dev"
        settings.screenscraper_devpassword = "secret"
        settings.screenscraper_softname = "preservarr"
        settings.metadata_language = "es"
        settings.save()

    @override_settings(
        SCREENSCRAPER_DEVID="env-dev",
        SCREENSCRAPER_DEVPASSWORD="env-secret",
        SCREENSCRAPER_SOFTNAME="env-soft",
    )
    def test_environment_credentials_take_precedence(self):
        app_settings = AppSetting.get_solo()
        app_settings.screenscraper_devid = ""
        app_settings.screenscraper_devpassword = ""
        app_settings.save()

        self.assertTrue(metadata.screen_scraper_configured())
        params = metadata._auth_params()
        self.assertEqual(params["devid"], "env-dev")
        self.assertEqual(params["devpassword"], "env-secret")
        self.assertEqual(params["softname"], "env-soft")

    @patch("apps.games.metadata._request_json")
    def test_demo_provider_needs_no_credentials(self, request_json):
        app_settings = AppSetting.get_solo()
        app_settings.metadata_provider = "demo"
        app_settings.metadata_language = "es"
        app_settings.screenscraper_devid = ""
        app_settings.screenscraper_devpassword = ""
        app_settings.save()

        result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["error"], None)
        self.assertEqual(result["updated"], 2)
        request_json.assert_not_called()
        self.assertTrue(
            Game.objects.filter(
                description__startswith="Sinopsis de demostración"
            ).count(),
            2,
        )

    def test_not_configured_is_reported(self):
        settings = AppSetting.get_solo()
        settings.screenscraper_devid = ""
        settings.save(update_fields=["screenscraper_devid"])

        result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["error"], "not_configured")

    @patch("apps.games.metadata.screen_scraper_system_id", return_value=None)
    def test_unsupported_platform_is_reported(self, system_id):
        result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["error"], "unsupported")

    @patch("apps.games.metadata.screen_scraper_system_id", return_value="1")
    @patch("apps.games.metadata._fetch_payload", return_value=PAYLOAD)
    def test_platform_update_counts_every_game(self, fetch, system_id):
        result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["error"], None)
        self.assertEqual(result["checked"], 2)
        self.assertEqual(result["updated"], 2)
        self.assertEqual(result["failed"], 0)
        self.assertTrue(
            Game.objects.filter(description="Sinopsis en español.").count(), 2
        )


class MetadataBackgroundJobTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.platform = Platform.objects.get(slug="snes")
        self.job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.METADATA,
            platform=self.platform,
            user=self.user,
        )

    @patch("apps.games.metadata.update_platform_metadata")
    def test_worker_updates_job_and_notifies(self, update_metadata):
        from apps.core.tasks import _run_metadata_update

        update_metadata.return_value = {
            "checked": 10,
            "updated": 4,
            "failed": 1,
            "error": None,
        }

        _run_metadata_update(self.job.pk)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(self.job.progress_current, 10)
        self.assertEqual(self.job.progress_total, 10)
        self.assertIn("4 games updated", self.job.message)
        self.assertTrue(
            Notification.objects.filter(
                user=self.user, title__contains="Metadata update finished"
            ).exists()
        )
