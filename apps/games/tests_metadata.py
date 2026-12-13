import json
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

    @patch(
        "apps.games.metadata._request_json",
        return_value={"systemes": [{"id": 1}]},
    )
    def test_test_metadata_provider_screenscraper(self, request_json):
        message = metadata.test_metadata_provider()

        self.assertIn("Connected to ScreenScraper", message)
        request_json.assert_called_once_with("systemesListe.php", {})

    @override_settings(DEBUG=True)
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

    @override_settings(DEBUG=False)
    def test_demo_provider_is_ignored_outside_debug(self):
        app_settings = AppSetting.get_solo()
        app_settings.metadata_provider = "demo"
        app_settings.save(update_fields=["metadata_provider"])

        self.assertEqual(metadata.metadata_provider(), "screenscraper")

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


ROMM_ROM = {
    "id": 42,
    "name": "Super Mario World",
    "fs_name_no_ext": "Super Mario World (USA)",
    "summary": "Mario explores Dinosaur Land.",
    "metadatum": {
        "genres": ["Platform"],
        "companies": ["Nintendo"],
        "developers": ["Nintendo EAD"],
        "publishers": ["Nintendo"],
        "first_release_date": 661737600000,
    },
}


class RommMetadataTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        app_settings = AppSetting.get_solo()
        app_settings.metadata_provider = "romm"
        app_settings.metadata_language = "en"
        app_settings.romm_url = "http://romm:8080"
        app_settings.romm_api_key = "rmm_test"
        app_settings.save()

    def test_extract_romm_metadata(self):
        result = metadata.extract_romm_metadata(ROMM_ROM)

        self.assertEqual(
            result["description"], "Mario explores Dinosaur Land."
        )
        self.assertEqual(result["developer"], "Nintendo EAD")
        self.assertEqual(result["publisher"], "Nintendo")
        self.assertEqual(result["genre"], "Platform")
        self.assertEqual(result["release_year"], 1990)

    @patch(
        "apps.games.metadata._fetch_romm_roms",
        return_value=[ROMM_ROM],
    )
    def test_platform_update_uses_romm(self, fetch_roms):
        result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["error"], None)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["updated"], 1)
        self.game.refresh_from_db()
        self.assertEqual(
            self.game.description, "Mario explores Dinosaur Land."
        )
        self.assertEqual(self.game.developer, "Nintendo EAD")
        fetch_roms.assert_called_once_with(self.platform)

    def test_romm_requires_url_and_api_key(self):
        app_settings = AppSetting.get_solo()
        app_settings.romm_api_key = ""
        app_settings.save(update_fields=["romm_api_key"])

        result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["error"], "not_configured")

    @patch(
        "apps.games.metadata._romm_request",
        return_value=[{"id": 1}, {"id": 2}],
    )
    def test_test_metadata_provider_romm(self, request):
        message = metadata.test_metadata_provider()

        self.assertIn("Connected to RomM", message)
        self.assertIn("2 platforms", message)
        request.assert_called_once_with("platforms")

    @patch("apps.games.metadata.urlopen")
    def test_romm_can_ignore_ssl_certificate(self, urlopen):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return None

            def read(self):
                return b"[]"

        urlopen.return_value = Response()
        app_settings = AppSetting.get_solo()
        app_settings.romm_ignore_ssl = True
        app_settings.save(update_fields=["romm_ignore_ssl"])

        metadata._romm_request("platforms")

        self.assertIsNotNone(urlopen.call_args.kwargs["context"])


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


class _FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class IGDBMetadataTests(TestCase):
    def setUp(self):
        metadata._igdb_token = None
        self.addCleanup(setattr, metadata, "_igdb_token", None)
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        settings_obj = AppSetting.get_solo()
        settings_obj.metadata_provider = "igdb"
        settings_obj.igdb_client_id = "client-id"
        settings_obj.igdb_client_secret = "client-secret"
        settings_obj.save(
            update_fields=[
                "metadata_provider",
                "igdb_client_id",
                "igdb_client_secret",
            ]
        )

    def test_igdb_is_configured_with_client_credentials(self):
        self.assertTrue(metadata.igdb_configured())
        self.assertTrue(metadata.metadata_provider_configured())

    def test_igdb_token_is_requested_and_cached(self):
        response = _FakeResponse(
            {"access_token": "token-123", "expires_in": 3600}
        )
        with patch(
            "apps.games.metadata.urlopen", return_value=response
        ) as request:
            token = metadata._igdb_token_request()
            again = metadata._igdb_token_request()

        self.assertEqual(token, "token-123")
        self.assertEqual(again, "token-123")
        self.assertEqual(request.call_count, 1)

    def test_igdb_platform_id_matches_the_catalogue_name(self):
        with patch(
            "apps.games.metadata._igdb_platforms",
            return_value=[
                {
                    "id": 19,
                    "name": "Super Nintendo Entertainment System",
                    "abbreviation": "SNES",
                    "slug": "snes",
                }
            ],
        ):
            self.assertEqual(metadata.igdb_platform_id(self.platform), "19")

    def test_igdb_search_query_filters_platform_and_escapes_title(self):
        with patch(
            "apps.games.metadata._igdb_request", return_value=[]
        ) as request:
            metadata._igdb_search_games('Super "Mario" World', "19")

        endpoint, body = request.call_args.args
        self.assertEqual(endpoint, "games")
        self.assertIn('search "Super \\"Mario\\" World";', body)
        self.assertIn("where platforms = (19)", body)
        self.assertIn("fields name,summary,storyline", body)

    def test_extract_igdb_metadata_maps_all_fields(self):
        metadata_dict = metadata.extract_igdb_metadata(
            {
                "name": "Super Mario World",
                "summary": "<p>Mario explores Dinosaur Land.</p>",
                "first_release_date": 662688000,
                "genres": [{"name": "Platform"}, {"name": "Adventure"}],
                "involved_companies": [
                    {
                        "developer": True,
                        "publisher": False,
                        "company": {"name": "Nintendo"},
                    },
                    {
                        "developer": False,
                        "publisher": True,
                        "company": {"name": "Nintendo"},
                    },
                ],
            }
        )

        self.assertEqual(
            metadata_dict["description"], "Mario explores Dinosaur Land."
        )
        self.assertEqual(metadata_dict["developer"], "Nintendo")
        self.assertEqual(metadata_dict["publisher"], "Nintendo")
        self.assertEqual(metadata_dict["genre"], "Platform, Adventure")
        self.assertEqual(metadata_dict["release_year"], 1991)

    def test_update_igdb_metadata_uses_the_best_title_match(self):
        with patch(
            "apps.games.metadata._igdb_search_games",
            return_value=[
                {
                    "name": "Super Mario World 2",
                    "summary": "Wrong game",
                },
                {
                    "name": "Super Mario World",
                    "summary": "Correct game",
                    "first_release_date": 662688000,
                    "genres": [{"name": "Platform"}],
                    "involved_companies": [
                        {
                            "developer": True,
                            "publisher": False,
                            "company": {"name": "Nintendo"},
                        }
                    ],
                },
            ],
        ):
            changed = metadata.update_game_metadata_igdb(
                self.game, "19"
            )

        self.assertTrue(changed)
        self.game.refresh_from_db()
        self.assertEqual(self.game.description, "Correct game")
        self.assertEqual(self.game.developer, "Nintendo")
        self.assertEqual(self.game.genre, "Platform")
        self.assertEqual(self.game.release_year, 1991)

    def test_update_platform_metadata_uses_igdb(self):
        with (
            patch(
                "apps.games.metadata.igdb_platform_id", return_value="19"
            ),
            patch(
                "apps.games.metadata.update_game_metadata_igdb",
                return_value=True,
            ) as update,
        ):
            result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["updated"], 1)
        update.assert_called_once()

    def test_test_metadata_provider_reports_igdb_platforms(self):
        with (
            patch(
                "apps.games.metadata._igdb_token_request",
                return_value="token",
            ),
            patch(
                "apps.games.metadata._igdb_platforms",
                return_value=[{"id": 1}, {"id": 2}],
            ),
        ):
            message = metadata.test_metadata_provider()

        self.assertIn("Connected to IGDB", message)
        self.assertIn("2 platforms", message)


class TheGamesDBMetadataTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        settings_obj = AppSetting.get_solo()
        settings_obj.metadata_provider = "thegamesdb"
        settings_obj.thegamesdb_api_key = "api-key"
        settings_obj.save(
            update_fields=["metadata_provider", "thegamesdb_api_key"]
        )

    def test_thegamesdb_is_configured_with_an_api_key(self):
        self.assertTrue(metadata.thegamesdb_configured())
        self.assertTrue(metadata.metadata_provider_configured())

    def test_thegamesdb_platform_id_matches_the_alias(self):
        with patch(
            "apps.games.metadata._thegamesdb_tables",
            return_value={
                "platforms": {
                    "6": {
                        "id": 6,
                        "name": "Super Nintendo Entertainment System",
                        "alias": "SNES",
                    }
                }
            },
        ):
            self.assertEqual(
                metadata.thegamesdb_platform_id(self.platform), "6"
            )

    def test_extract_thegamesdb_metadata_maps_all_fields(self):
        tables = {
            "genres": {"1": {"id": 1, "name": "Platform"}},
            "developers": {"2": {"id": 2, "name": "Nintendo EAD"}},
            "publishers": {"3": {"id": 3, "name": "Nintendo"}},
        }
        result = metadata.extract_thegamesdb_metadata(
            {
                "game_title": "Super Mario World",
                "overview": "<p>Mario explores Dinosaur Land.</p>",
                "release_date": "1990-11-21",
                "genres": [1],
                "developers": [2],
                "publishers": [3],
            },
            tables,
        )

        self.assertEqual(
            result["description"], "Mario explores Dinosaur Land."
        )
        self.assertEqual(result["developer"], "Nintendo EAD")
        self.assertEqual(result["publisher"], "Nintendo")
        self.assertEqual(result["genre"], "Platform")
        self.assertEqual(result["release_year"], 1990)

    def test_update_thegamesdb_metadata_uses_the_best_match(self):
        tables = {
            "genres": {"1": {"id": 1, "name": "Platform"}},
            "developers": {"2": {"id": 2, "name": "Nintendo EAD"}},
            "publishers": {"3": {"id": 3, "name": "Nintendo"}},
        }
        with (
            patch(
                "apps.games.metadata._thegamesdb_search_games",
                return_value=[
                    {"game_title": "Super Mario World 2", "overview": "Wrong"},
                    {
                        "game_title": "Super Mario World",
                        "overview": "Correct",
                        "release_date": "1990-11-21",
                        "genres": [1],
                        "developers": [2],
                        "publishers": [3],
                    },
                ],
            ),
            patch(
                "apps.games.metadata._thegamesdb_tables",
                return_value=tables,
            ),
        ):
            changed = metadata.update_game_metadata_thegamesdb(
                self.game, "6"
            )

        self.assertTrue(changed)
        self.game.refresh_from_db()
        self.assertEqual(self.game.description, "Correct")
        self.assertEqual(self.game.developer, "Nintendo EAD")
        self.assertEqual(self.game.genre, "Platform")
        self.assertEqual(self.game.release_year, 1990)

    def test_update_platform_metadata_uses_thegamesdb(self):
        with (
            patch(
                "apps.games.metadata.thegamesdb_platform_id",
                return_value="6",
            ),
            patch(
                "apps.games.metadata.update_game_metadata_thegamesdb",
                return_value=True,
            ) as update,
        ):
            result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["updated"], 1)
        update.assert_called_once()

    def test_test_metadata_provider_reports_thegamesdb(self):
        with patch(
            "apps.games.metadata._thegamesdb_tables",
            return_value={"platforms": {"1": {}, "2": {}}},
        ):
            message = metadata.test_metadata_provider()

        self.assertIn("Connected to TheGamesDB", message)
        self.assertIn("2 platforms", message)


class MobyGamesMetadataTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        settings_obj = AppSetting.get_solo()
        settings_obj.metadata_provider = "mobygames"
        settings_obj.mobygames_api_key = "api-key"
        settings_obj.save(
            update_fields=["metadata_provider", "mobygames_api_key"]
        )

    def test_mobygames_is_configured_with_an_api_key(self):
        self.assertTrue(metadata.mobygames_configured())
        self.assertTrue(metadata.metadata_provider_configured())

    def test_mobygames_platform_id_matches_the_name(self):
        with patch(
            "apps.games.metadata._mobygames_platforms",
            return_value=[
                {"platform_id": 6, "platform_name": "SNES"},
            ],
        ):
            self.assertEqual(
                metadata.mobygames_platform_id(self.platform), "6"
            )

    def test_extract_mobygames_metadata_maps_all_available_fields(self):
        result = metadata.extract_mobygames_metadata(
            {
                "title": "Super Mario World",
                "description": "<p>Mario explores Dinosaur Land.</p>",
                "genres": [
                    {"genre_id": 1, "genre_name": "Action"},
                    {"genre_id": 2, "genre_name": "Platform"},
                ],
                "platforms": [
                    {
                        "platform_id": 6,
                        "platform_name": "SNES",
                        "first_release_date": "1990-11-21",
                    }
                ],
            },
            "6",
        )

        self.assertEqual(
            result["description"], "Mario explores Dinosaur Land."
        )
        self.assertEqual(result["genre"], "Action, Platform")
        self.assertEqual(result["release_year"], 1990)
        self.assertNotIn("developer", result)
        self.assertNotIn("publisher", result)

    def test_update_mobygames_metadata_uses_the_best_match(self):
        with patch(
            "apps.games.metadata._mobygames_search_games",
            return_value=[
                {"title": "Super Mario World 2", "description": "Wrong"},
                {
                    "title": "Super Mario World",
                    "description": "Correct",
                    "genres": [{"genre_name": "Platform"}],
                    "platforms": [
                        {
                            "platform_id": 6,
                            "first_release_date": "1990-11-21",
                        }
                    ],
                },
            ],
        ):
            changed = metadata.update_game_metadata_mobygames(
                self.game, "6"
            )

        self.assertTrue(changed)
        self.game.refresh_from_db()
        self.assertEqual(self.game.description, "Correct")
        self.assertEqual(self.game.genre, "Platform")
        self.assertEqual(self.game.release_year, 1990)

    def test_update_platform_metadata_uses_mobygames(self):
        with (
            patch(
                "apps.games.metadata.mobygames_platform_id",
                return_value="6",
            ),
            patch(
                "apps.games.metadata.update_game_metadata_mobygames",
                return_value=True,
            ) as update,
        ):
            result = metadata.update_platform_metadata(self.platform)

        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["updated"], 1)
        update.assert_called_once()

    def test_test_metadata_provider_reports_mobygames(self):
        with patch(
            "apps.games.metadata._mobygames_platforms",
            return_value=[{"platform_id": 1}, {"platform_id": 2}],
        ):
            message = metadata.test_metadata_provider()

        self.assertIn("Connected to MobyGames", message)
        self.assertIn("2 platforms", message)


class ProviderIdLookupTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )

    def test_igdb_uses_the_stored_id(self):
        self.game.igdb_id = 1234
        game_id = self.game.igdb_id
        self.game.save(update_fields=["igdb_id"])
        with (
            patch(
                "apps.games.metadata._igdb_game_by_id",
                return_value={
                    "name": "Super Mario World",
                    "summary": "ID metadata",
                    "genres": [{"name": "Platform"}],
                },
            ) as by_id,
            patch("apps.games.metadata._igdb_search_games") as search,
        ):
            changed = metadata.update_game_metadata_igdb(
                self.game, "19"
            )

        self.assertTrue(changed)
        by_id.assert_called_once_with(game_id)
        search.assert_not_called()

    def test_mobygames_uses_the_stored_id(self):
        self.game.mobygames_id = 5678
        game_id = self.game.mobygames_id
        self.game.save(update_fields=["mobygames_id"])
        with (
            patch(
                "apps.games.metadata._mobygames_game_by_id",
                return_value={
                    "title": "Super Mario World",
                    "description": "ID metadata",
                    "genres": [{"genre_name": "Platform"}],
                    "platforms": [],
                },
            ) as by_id,
            patch("apps.games.metadata._mobygames_search_games") as search,
        ):
            changed = metadata.update_game_metadata_mobygames(
                self.game, "6"
            )

        self.assertTrue(changed)
        by_id.assert_called_once_with(game_id)
        search.assert_not_called()

    def test_thegamesdb_uses_the_stored_id(self):
        self.game.thegamesdb_id = 9012
        game_id = self.game.thegamesdb_id
        self.game.save(update_fields=["thegamesdb_id"])
        with (
            patch(
                "apps.games.metadata._thegamesdb_game_by_id",
                return_value={
                    "game_title": "Super Mario World",
                    "overview": "ID metadata",
                    "genres": [],
                },
            ) as by_id,
            patch("apps.games.metadata._thegamesdb_search_games") as search,
            patch(
                "apps.games.metadata._thegamesdb_tables",
                return_value={},
            ),
        ):
            changed = metadata.update_game_metadata_thegamesdb(
                self.game, "6"
            )

        self.assertTrue(changed)
        by_id.assert_called_once_with(game_id)
        search.assert_not_called()

    def test_screenscraper_uses_the_stored_id(self):
        self.game.screenscraper_id = 3456
        game_id = self.game.screenscraper_id
        self.game.save(update_fields=["screenscraper_id"])
        payload = {
            "nom": "Super Mario World",
            "synopsis": [{"langue": "en", "text": "ID metadata"}],
        }
        with (
            patch(
                "apps.games.metadata._fetch_screenscraper_game",
                return_value=payload,
            ) as by_id,
            patch("apps.games.metadata._fetch_payload") as search,
        ):
            changed = metadata.update_game_metadata(
                self.game, "1", "en"
            )

        self.assertTrue(changed)
        by_id.assert_called_once_with(game_id)
        search.assert_not_called()
