from django.test import TestCase
from django.urls import reverse

from apps.games.models import Game
from apps.platforms.models import Platform


class GameViewTests(TestCase):
    def setUp(self):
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

    def test_game_list_and_search(self):
        response = self.client.get(reverse("games:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")

        response = self.client.get(reverse("games:list"), {"q": "zelda"})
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
