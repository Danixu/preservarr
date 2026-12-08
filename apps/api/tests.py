from django.test import TestCase

from apps.core.models import ApiKey
from apps.games.models import Game
from apps.platforms.models import Platform


class ApiTests(TestCase):
    def setUp(self):
        self.api_key = ApiKey.objects.create(name="tests")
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
