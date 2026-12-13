from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.core.models import ApiKey
from apps.games.models import Game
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
