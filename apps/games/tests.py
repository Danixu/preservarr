from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.games.models import Game
from apps.platforms.models import Platform


class GameViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.create(name="Super Nintendo", manufacturer="Nintendo")
        self.game = Game.objects.create(
            title="Super Mario World",
            platform=self.platform,
            release_year=1990,
            status=Game.Status.IMPORTED,
        )

    def test_game_slug_and_sort_title_are_generated(self):
        self.assertEqual(self.game.slug, "super-mario-world")
        self.assertEqual(self.game.sort_title, "super mario world")

    def test_platform_browser_lists_platforms(self):
        response = self.client.get(reverse("games:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Nintendo")
        self.assertContains(response, "1 owned")

    def test_platform_catalogue_lists_games(self):
        response = self.client.get(reverse("games:platform", args=[self.platform.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")

    def test_platform_catalogue_filters_by_status(self):
        Game.objects.create(
            title="F-Zero", platform=self.platform, status=Game.Status.MISSING
        )
        url = reverse("games:platform", args=[self.platform.pk])

        owned = self.client.get(url, {"status": "owned"})
        self.assertContains(owned, "Super Mario World")
        self.assertNotContains(owned, "F-Zero")

        missing = self.client.get(url, {"status": "missing"})
        self.assertContains(missing, "F-Zero")
        self.assertNotContains(missing, "Super Mario World")

    def test_global_search(self):
        response = self.client.get(reverse("games:search"), {"q": "mario"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")

        response = self.client.get(reverse("games:search"), {"q": "zelda"})
        self.assertNotContains(response, "Super Mario World")

    def test_game_detail(self):
        response = self.client.get(self.game.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")
        self.assertContains(response, "Super Nintendo")

    def test_create_game(self):
        response = self.client.post(
            reverse("games:add"),
            {
                "title": "Chrono Trigger",
                "platform": self.platform.pk,
                "region": "usa",
                "release_year": 1995,
                "developer": "Square",
                "publisher": "Square",
                "genre": "Role-playing",
                "status": "wanted",
                "monitored": "on",
                "cover_url": "",
                "description": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Game.objects.filter(title="Chrono Trigger").exists())

    def test_delete_game(self):
        response = self.client.post(reverse("games:delete", args=[self.game.pk]))
        self.assertRedirects(response, reverse("games:list"))
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())
