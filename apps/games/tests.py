from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from apps.games import covers
from apps.games.models import Game
from apps.platforms.models import Platform


@override_settings(PRESERVARR_FETCH_COVERS=False)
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

    def test_add_game_option_is_removed(self):
        with self.assertRaises(NoReverseMatch):
            reverse("games:add")

    def test_platform_catalogue_table_view(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]), {"view": "table"}
        )
        self.assertContains(response, "data-table")
        self.assertNotContains(response, "game-grid")

    def test_game_detail(self):
        response = self.client.get(self.game.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")
        self.assertContains(response, "Super Nintendo")

    def test_delete_game(self):
        response = self.client.post(reverse("games:delete", args=[self.game.pk]))
        self.assertRedirects(response, reverse("games:list"))
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())

    @patch("apps.games.views.start_cover_update")
    def test_platform_cover_button_updates_whole_platform(self, start_update):
        from apps.core.models import BackgroundJob

        job = BackgroundJob(kind=BackgroundJob.Kind.COVERS)
        start_update.return_value = (job, True)
        response = self.client.post(
            reverse("games:platform_covers", args=[self.platform.pk])
        )
        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        start_update.assert_called_once_with(self.platform, self.user)
        self.assertContains(
            self.client.get(
                reverse("games:platform", args=[self.platform.pk])
            ),
            "Update covers",
        )

    @patch("apps.games.views.start_cover_update")
    def test_platform_cover_button_reuses_running_job(self, start_update):
        from apps.core.models import BackgroundJob

        job = BackgroundJob(kind=BackgroundJob.Kind.COVERS)
        start_update.return_value = (job, False)
        response = self.client.post(
            reverse("games:platform_covers", args=[self.platform.pk]),
            follow=True,
        )
        self.assertContains(response, "already running")

    def test_platform_cover_button_requires_post(self):
        response = self.client.get(
            reverse("games:platform_covers", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 405)


@override_settings(PRESERVARR_FETCH_COVERS=True, PRESERVARR_VALIDATE_COVERS=False)
class CoverServiceTests(TestCase):
    def setUp(self):
        covers._index_cache.clear()
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World",
            platform=self.platform,
            region=Game.Region.USA,
        )

    @patch(
        "apps.games.covers._fetch_index",
        return_value=(
            "Super Mario World (Europe).png",
            "Super Mario World (USA).png",
            "Super Mario World 2 - Yoshi's Island (USA).png",
        ),
    )
    def test_fetch_cover_for_game(self, fetch_index):
        self.assertTrue(covers.fetch_cover_for_game(self.game))
        self.game.refresh_from_db()
        self.assertIn("Super%20Mario%20World%20%28USA%29.png", self.game.cover_url)
        fetch_index.assert_called_once()

    @patch(
        "apps.games.covers._fetch_index",
        return_value=("Chrono Trigger (USA).png",),
    )
    def test_fetch_skips_existing_cover(self, fetch_index):
        self.game.cover_url = "https://example.com/cover.png"
        self.game.save(update_fields=["cover_url"])

        self.assertFalse(covers.fetch_cover_for_game(self.game))
        fetch_index.assert_not_called()

    @patch(
        "apps.games.covers._fetch_index",
        return_value=(
            "Super Mario World (USA).png",
            "F-Zero (USA).png",
        ),
    )
    def test_update_platform_covers_only_missing(self, fetch_index):
        existing = Game.objects.create(
            title="F-Zero",
            platform=self.platform,
            cover_url="https://example.com/f-zero.png",
        )

        result = covers.update_platform_covers(self.platform)

        self.assertEqual(result["error"], None)
        self.assertEqual(result["updated"], 1)
        self.game.refresh_from_db()
        existing.refresh_from_db()
        self.assertTrue(self.game.cover_url)
        self.assertEqual(existing.cover_url, "https://example.com/f-zero.png")
        fetch_index.assert_called_once()

    def test_unsupported_platform(self):
        platform = Platform.objects.get(slug="switch")
        result = covers.update_platform_covers(platform)
        self.assertEqual(result["error"], "unsupported")

    def test_match_prefers_retail_over_demo(self):
        match = covers._match_filename(
            "Mario Kart DS",
            "USA",
            (
                "Mario Kart DS (USA) (Demo) (Kiosk).png",
                "Mario Kart DS (USA).png",
            ),
        )
        self.assertEqual(match, "Mario Kart DS (USA).png")

    def test_match_handles_articles_moved_to_the_end(self):
        match = covers._match_filename(
            "The Legend of Zelda: Ocarina of Time",
            "USA",
            (
                "Legend of Zelda, The - Ocarina of Time (USA) (GameCube).png",
                "Legend of Zelda, The - Ocarina of Time (USA).png",
            ),
        )
        self.assertEqual(
            match, "Legend of Zelda, The - Ocarina of Time (USA).png"
        )

    @override_settings(
        PRESERVARR_FETCH_COVERS=True, PRESERVARR_VALIDATE_COVERS=True
    )
    @patch("apps.games.covers.probe_cover_url")
    @patch(
        "apps.games.covers._fetch_index",
        return_value=(
            "Super Mario World (USA) (Demo).png",
            "Super Mario World (USA).png",
        ),
    )
    def test_fetch_skips_broken_image(self, fetch_index, probe):
        probe.side_effect = lambda url: False if "Demo" in url else True
        self.assertTrue(covers.fetch_cover_for_game(self.game))
        self.game.refresh_from_db()
        self.assertIn("Super%20Mario%20World%20%28USA%29.png", self.game.cover_url)


class GameCoverViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="cover-tester", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.get(slug="snes")
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )

    @patch("apps.games.views.fetch_cover_for_game")
    def test_game_cover_button(self, fetch_cover):
        fetch_cover.return_value = True
        response = self.client.post(
            reverse("games:cover", args=[self.game.pk]), {"force": "0"}
        )
        self.assertRedirects(response, self.game.get_absolute_url())
        fetch_cover.assert_called_once_with(self.game, force=False)

    @patch("apps.games.views.fetch_cover_for_game")
    def test_force_cover_button(self, fetch_cover):
        fetch_cover.return_value = True
        response = self.client.post(
            reverse("games:cover", args=[self.game.pk]), {"force": "1"}
        )
        self.assertRedirects(response, self.game.get_absolute_url())
        fetch_cover.assert_called_once_with(self.game, force=True)

    @patch(
        "apps.games.covers._fetch_index",
        return_value=("Super Mario World (USA).png",),
    )
    def test_update_platform_covers_is_scoped_to_platform(self, fetch_index):
        other_platform = Platform.objects.get(slug="nes")
        other_game = Game.objects.create(
            title="Super Mario Bros.", platform=other_platform
        )

        covers.update_platform_covers(self.platform)

        other_game.refresh_from_db()
        self.assertEqual(other_game.cover_url, "")

    @override_settings(
        PRESERVARR_FETCH_COVERS=True, PRESERVARR_VALIDATE_COVERS=True
    )
    @patch("apps.games.covers.probe_cover_url", side_effect=[False, True])
    @patch(
        "apps.games.covers._fetch_index",
        return_value=("Super Mario World (USA).png",),
    )
    def test_update_repairs_broken_cover(self, fetch_index, probe):
        self.game.cover_url = "https://example.com/broken.png"
        self.game.save(update_fields=["cover_url"])

        result = covers.update_platform_covers(
            self.platform, only_missing=False
        )

        self.game.refresh_from_db()
        self.assertEqual(result["repaired"], 1)
        self.assertIn("Super%20Mario%20World%20%28USA%29.png", self.game.cover_url)

    def test_one_game_one_rom_uses_global_region_order(self):
        from apps.core.models import AppSetting

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_regions = ["spain", "europe", "usa"]
        app_settings.save(update_fields=["one_game_one_rom_regions"])
        for region, title in (
            (Game.Region.SPAIN, "Same Game (Spain)"),
            (Game.Region.EUROPE, "Same Game (Europe)"),
            (Game.Region.USA, "Same Game (USA)"),
        ):
            Game.objects.create(
                title=title,
                platform=self.platform,
                region=region,
                variant_group="Same Game",
            )

        url = reverse("games:platform", args=[self.platform.pk])
        response = self.client.get(url)
        self.assertContains(response, "Same Game (Spain)")
        self.assertNotContains(response, "Same Game (Europe)")
        self.assertNotContains(response, "Same Game (USA)")

        response = self.client.get(url, {"variants": "all"})
        self.assertContains(response, "Same Game (Spain)")
        self.assertContains(response, "Same Game (Europe)")
        self.assertContains(response, "Same Game (USA)")

    def test_platform_region_override(self):
        from apps.core.models import AppSetting

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_regions = ["spain", "europe", "usa"]
        app_settings.save(update_fields=["one_game_one_rom_regions"])
        self.platform.use_global_one_game_one_rom = False
        self.platform.one_game_one_rom_regions = ["usa", "europe"]
        self.platform.save(
            update_fields=[
                "use_global_one_game_one_rom",
                "one_game_one_rom_regions",
            ]
        )
        for region, title in (
            (Game.Region.SPAIN, "Override Game (Spain)"),
            (Game.Region.EUROPE, "Override Game (Europe)"),
            (Game.Region.USA, "Override Game (USA)"),
        ):
            Game.objects.create(
                title=title,
                platform=self.platform,
                region=region,
                variant_group="Override Game",
            )

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(response, "Override Game (USA)")
        self.assertNotContains(response, "Override Game (Spain)")
        self.assertNotContains(response, "Override Game (Europe)")


@override_settings(PRESERVARR_FETCH_COVERS=True, PRESERVARR_VALIDATE_COVERS=False)
class CoverBackgroundJobTests(TestCase):
    def setUp(self):
        from apps.core.models import BackgroundJob

        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.platform = Platform.objects.get(slug="snes")
        self.job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.COVERS,
            platform=self.platform,
            user=self.user,
        )

    @patch("apps.games.covers.update_platform_covers")
    def test_worker_updates_every_game_and_notifies(self, update_covers):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_cover_update

        update_covers.return_value = {
            "checked": 10,
            "updated": 4,
            "broken": 1,
            "error": None,
        }
        _run_cover_update(self.job.pk)

        update_covers.assert_called_once_with(
            self.platform, only_missing=False, verify_existing=True
        )
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, BackgroundJob.Status.SUCCESS)
        notification = self.user.notifications.get()
        self.assertEqual(notification.level, "success")
        self.assertIn("4 covers", notification.message)
        self.assertIn(self.platform.name, notification.title)

    @patch("apps.games.covers.update_platform_covers")
    def test_worker_records_failures(self, update_covers):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_cover_update

        update_covers.return_value = {
            "checked": 0,
            "updated": 0,
            "broken": 0,
            "error": "network down",
        }
        _run_cover_update(self.job.pk)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, BackgroundJob.Status.ERROR)
        notification = self.user.notifications.get()
        self.assertEqual(notification.level, "error")

    @patch("apps.core.tasks.threading.Thread")
    def test_start_is_idempotent_while_running(self, thread_cls):
        from apps.core.tasks import start_cover_update

        self.job.delete()
        job, started = start_cover_update(self.platform, self.user)
        self.assertTrue(started)
        self.assertEqual(job.status, "running")
        thread_cls.return_value.start.assert_called_once()

        existing, started_again = start_cover_update(self.platform, self.user)
        self.assertFalse(started_again)
        self.assertEqual(existing.pk, job.pk)
