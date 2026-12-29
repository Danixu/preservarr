import io
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import ANY, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from PIL import Image

from apps.core.models import BackgroundJob
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games import covers
from apps.games.models import Game
from apps.indexers.models import Indexer
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


@override_settings(
    PRESERVARR_FETCH_COVERS=False,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "preservarr-default-cache-tests",
        },
        "catalogue": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "preservarr-catalogue-cache-tests",
        },
    },
)
class CatalogueCacheTests(TestCase):
    def setUp(self):
        from django.core.cache import caches

        caches["default"].clear()
        caches["catalogue"].clear()
        self.platform = Platform.objects.create(name="Cache platform")
        self.game = Game.objects.create(
            title="Cache game",
            platform=self.platform,
            status=Game.Status.MISSING,
        )

    def test_counts_are_cached_until_explicitly_invalidated(self):
        from apps.games.cache import (
            cached_platform_game_counts,
            invalidate_catalogue_cache,
        )

        first = cached_platform_game_counts(self.platform)
        self.assertEqual(first["owned"], 0)

        Game.objects.filter(pk=self.game.pk).update(status=Game.Status.OWNED)
        self.assertEqual(
            cached_platform_game_counts(self.platform)["owned"], 0
        )

        invalidate_catalogue_cache()
        self.assertEqual(
            cached_platform_game_counts(self.platform)["owned"], 1
        )

    def test_game_save_invalidates_the_cached_counts(self):
        from apps.games.cache import cached_platform_game_counts

        self.assertEqual(
            cached_platform_game_counts(self.platform)["owned"], 0
        )
        self.game.status = Game.Status.OWNED
        self.game.save(update_fields=["status"])

        self.assertEqual(
            cached_platform_game_counts(self.platform)["owned"], 1
        )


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
            status=Game.Status.OWNED,
        )

    def test_game_slug_and_sort_title_are_generated(self):
        self.assertEqual(self.game.slug, "super-mario-world")
        self.assertEqual(self.game.sort_title, "super mario world")

    def test_platform_browser_lists_platforms(self):
        response = self.client.get(reverse("games:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Nintendo")
        self.assertContains(response, "1 owned")

    def test_platform_index_can_sort_by_name(self):
        first = Platform.objects.create(
            name="Zeta Console",
            manufacturer="Alpha",
            sort_order=1,
            managed=True,
        )
        second = Platform.objects.create(
            name="Alpha Console",
            manufacturer="Zeta",
            sort_order=2,
            managed=True,
        )
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])

        default = self.client.get(reverse("games:list"))
        ordered = [
            platform
            for platform in default.context["object_list"]
            if platform.pk in {first.pk, second.pk}
        ]
        self.assertEqual([platform.pk for platform in ordered], [first.pk, second.pk])

        response = self.client.get(reverse("games:list"), {"sort": "name"})
        ordered = [
            platform
            for platform in response.context["object_list"]
            if platform.pk in {first.pk, second.pk}
        ]
        self.assertEqual([platform.pk for platform in ordered], [second.pk, first.pk])

    def test_platform_catalogue_lists_games(self):
        response = self.client.get(reverse("games:platform", args=[self.platform.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")

    def test_games_index_shows_arcade_romset_badge_only(self):
        arcade = Platform.objects.get(slug="arcade")
        arcade.managed = True
        arcade.mame_version = "0.289"
        arcade.set_layout = "merged"
        arcade.save(update_fields=["managed", "mame_version", "set_layout"])

        response = self.client.get(reverse("games:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Set: merged · MAME 0.289")
        self.assertContains(response, "romset-badge-static")
        self.assertEqual(
            response.content.decode().count("Set: merged · MAME 0.289"), 1
        )

    def test_platform_games_listing_shows_arcade_romset_badge_and_modal(self):
        arcade = Platform.objects.get(slug="arcade")
        arcade.managed = True
        arcade.mame_version = "0.289"
        arcade.set_layout = "merged"
        arcade.save(update_fields=["managed", "mame_version", "set_layout"])
        Game.objects.create(title="Pac-Man", platform=arcade)

        response = self.client.get(
            reverse("games:platform", args=[arcade.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Set: merged · MAME 0.289")
        self.assertContains(response, "data-romset-layout-open")
        self.assertContains(
            response,
            f'data-layout-url="{reverse("platforms:mame_layout", args=[arcade.pk])}"',
        )
        self.assertContains(response, "data-romset-modal")
        self.assertContains(response, 'name="set_layout"')

        other = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertNotContains(other, "data-romset-layout-open")
        self.assertNotContains(other, "data-romset-modal")

    def test_platform_table_can_sort_by_every_column(self):
        from apps.games.cache import invalidate_catalogue_cache

        self.game.release_year = 1995
        self.game.region = Game.Region.USA
        self.game.save(update_fields=["release_year", "region"])
        older = Game.objects.create(
            title="Older Game",
            platform=self.platform,
            release_year=1990,
            region=Game.Region.JAPAN,
            status=Game.Status.MISSING,
        )
        empty = Game.objects.create(
            title="Empty Game",
            platform=self.platform,
            release_year=2000,
            region=Game.Region.EUROPE,
            status=Game.Status.MISSING,
        )
        root = RootFolder.objects.create(
            path="/tmp/platform-sort-tests", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="mario-1.sfc",
            file_name="mario-1.sfc",
            validation=GameFile.Validation.VALID,
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="mario-2.sfc",
            file_name="mario-2.sfc",
            validation=GameFile.Validation.VALID,
        )
        GameFile.objects.create(
            root=root,
            game=older,
            relative_path="older.sfc",
            file_name="older.sfc",
            validation=GameFile.Validation.INVALID,
        )
        invalidate_catalogue_cache()
        url = reverse("games:platform", args=[self.platform.pk])

        by_files = self.client.get(url, {"sort": "files", "dir": "desc"})
        self.assertEqual(
            [game.pk for game in by_files.context["object_list"]],
            [self.game.pk, older.pk, empty.pk],
        )
        by_year = self.client.get(url, {"sort": "year", "dir": "asc"})
        self.assertEqual(
            [game.pk for game in by_year.context["object_list"]],
            [older.pk, self.game.pk, empty.pk],
        )
        by_verified = self.client.get(
            url, {"sort": "verified", "dir": "desc"}
        )
        self.assertEqual(
            by_verified.context["object_list"][0].pk, self.game.pk
        )
        by_region = self.client.get(url, {"sort": "region", "dir": "asc"})
        self.assertEqual(
            by_region.context["object_list"][0].region,
            Game.Region.EUROPE,
        )

    def test_platform_counts_match_paginator_with_multiple_files(self):
        Game.objects.create(
            title="Second Game",
            platform=self.platform,
            status=Game.Status.OWNED,
        )
        root = RootFolder.objects.create(
            path="/tmp/platform-count-tests", platform=self.platform
        )
        for index in range(4):
            GameFile.objects.create(
                root=root,
                game=self.game,
                relative_path=f"Super Mario World {index}.sfc",
                file_name=f"Super Mario World {index}.sfc",
            )

        detail = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        counts = detail.context["counts"]
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["owned"], 2)
        self.assertEqual(detail.context["paginator"].count, counts["total"])

        index = self.client.get(reverse("games:list"))
        card = next(
            platform
            for platform in index.context["object_list"]
            if platform.pk == self.platform.pk
        )
        self.assertEqual(card.game_count, counts["total"])
        self.assertEqual(card.owned_count, counts["owned"])

    def test_platform_catalogue_links_back_to_the_platform_list(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertContains(response, 'class="back-link"')
        self.assertContains(response, reverse("games:list"))

    def test_platform_catalogue_actions_are_translated(self):
        session = self.client.session
        session["preservarr_language"] = "es"
        session.save()

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertContains(response, "Explorar el catálogo de la plataforma")
        self.assertContains(response, "Todas las plataformas")
        self.assertContains(response, "Previsualizar renombrado")
        self.assertContains(response, "Actualizar carátulas")
        self.assertContains(response, "Actualizar metadatos")
        self.assertNotContains(response, "Browse the platform catalogue")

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

    def test_platform_catalogue_filters_by_region(self):
        self.game.region = Game.Region.USA
        self.game.save(update_fields=["region"])
        europe = Game.objects.create(
            title="European Game",
            platform=self.platform,
            region=Game.Region.EUROPE,
        )

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"region": "europe", "view": "table"},
        )

        self.assertContains(response, europe.title)
        self.assertNotContains(response, self.game.title)
        self.assertEqual(response.context["region_filter"], "europe")

    def test_platform_catalogue_filters_by_unverified_validation(self):
        unverified_game = Game.objects.create(
            title="Unverified Game", platform=self.platform
        )
        root = RootFolder.objects.create(
            path="/tmp/unverified-filter-tests", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=unverified_game,
            relative_path="Unverified Game.sfc",
            file_name="Unverified Game.sfc",
            validation=GameFile.Validation.UNVERIFIED,
        )

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"status": "unverified", "view": "table"},
        )

        self.assertContains(response, "Unverified Game")
        self.assertNotContains(response, "Super Mario World")
        self.assertEqual(response.context["counts"]["unverified"], 1)


    def test_global_search(self):
        response = self.client.get(reverse("games:search"), {"q": "mario"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")

        response = self.client.get(reverse("games:search"), {"q": "zelda"})
        self.assertNotContains(response, "Super Mario World")

    def test_add_game_option_is_removed(self):
        with self.assertRaises(NoReverseMatch):
            reverse("games:add")

    def test_game_form_does_not_expose_status_or_platform(self):
        response = self.client.get(
            reverse("games:edit", args=[self.game.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("status", response.context["form"].fields)
        self.assertNotIn("platform", response.context["form"].fields)

    def test_game_detail_has_one_edit_action_inside_a_modal(self):
        response = self.client.get(self.game.get_absolute_url())

        self.assertContains(response, "data-game-edit-modal")
        self.assertContains(response, "data-game-edit-open")
        self.assertContains(response, "data-game-delete-modal")
        self.assertContains(response, "data-game-delete-open")
        self.assertEqual(response.content.count(b"data-game-edit-open"), 1)
        self.assertNotContains(response, "Edit metadata")

    def test_editing_a_game_keeps_the_platform(self):
        other_platform = Platform.objects.create(name="Mega Drive")
        response = self.client.post(
            reverse("games:edit", args=[self.game.pk]),
            {
                "title": "Super Mario World 2",
                "platform": other_platform.pk,
                "region": Game.Region.USA,
                "release_year": "1991",
                "developer": "Nintendo",
                "publisher": "Nintendo",
                "genre": "Platform",
                "monitored": "on",
                "description": "Updated.",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        self.game.refresh_from_db()
        self.assertEqual(self.game.title, "Super Mario World 2")
        self.assertEqual(self.game.platform, self.platform)

    def test_platform_catalogue_table_view(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]), {"view": "table"}
        )
        self.assertContains(response, "data-table")
        self.assertNotContains(response, "game-grid")
        self.assertEqual(response.cookies["preservarr_games_view"].value, "table")

    def test_platform_catalogue_defaults_to_table(self):
        response = self.client.get(reverse("games:platform", args=[self.platform.pk]))
        self.assertEqual(response.context["view_mode"], "table")
        self.assertContains(response, "data-table")

    def test_platform_games_events_stream_status_snapshot(self):
        response = self.client.get(
            reverse("games:platform_events", args=[self.platform.pk]),
            {"ids": f"{self.game.pk}"},
        )

        self.assertEqual(response["Content-Type"], "text/event-stream")
        iterator = iter(response.streaming_content)
        payload = b""
        try:
            for _chunk in range(2):
                payload += next(iterator)
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()
        self.assertIn(b"event: snapshot", payload)
        self.assertIn(str(self.game.pk).encode(), payload)
        self.assertIn(b"status_badge", payload)
        self.assertIn(b'"counts"', payload)
        self.assertIn(b'"owned"', payload)
        self.assertIn(b'"unverified"', payload)
        self.assertIn(b'"verification_status"', payload)

    def test_platform_games_events_keep_the_request_language(self):
        session = self.client.session
        session["preservarr_language"] = "es"
        session.save()
        response = self.client.get(
            reverse("games:platform_events", args=[self.platform.pk]),
            {"ids": f"{self.game.pk}"},
        )

        iterator = iter(response.streaming_content)
        payload = b""
        try:
            for _chunk in range(2):
                payload += next(iterator)
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()

        self.assertIn(
            '"status_label":"En biblioteca"'.encode(), payload
        )

    def test_status_and_verification_labels_are_translated(self):
        from django.utils import translation

        with translation.override("es"):
            self.assertEqual(
                str(self.game.display_status_label), "En biblioteca"
            )

        self.game.status = Game.Status.MISSING
        self.game.monitored = True
        self.game.save(update_fields=["status", "monitored"])
        with translation.override("es"):
            self.assertEqual(
                str(self.game.display_status_label), "Monitorizado"
            )

    def test_platform_index_events_stream_library_counts(self):
        response = self.client.get(
            reverse("games:platform_index_events"),
            {"ids": f"{self.platform.pk}"},
        )

        self.assertEqual(response["Content-Type"], "text/event-stream")
        iterator = iter(response.streaming_content)
        payload = b""
        try:
            for _chunk in range(2):
                payload += next(iterator)
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()
        self.assertIn(b"event: snapshot", payload)
        self.assertIn(str(self.platform.pk).encode(), payload)
        self.assertIn(b"owned_count", payload)
        self.assertIn(b"downloading_count", payload)

    def test_platform_table_has_live_updates_and_busy_forms(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertContains(response, "data-games-live")
        self.assertContains(response, "data-auto-search-form")
        self.assertContains(response, "data-game-row")
        self.assertContains(
            response, f'data-game-actions="{self.game.pk}"'
        )

    def test_platform_catalogue_table_shows_verification(self):
        root = RootFolder.objects.create(
            path="/tmp/preservarr-tests", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="Super Mario World.sfc",
            file_name="Super Mario World.sfc",
            size_bytes=1024,
            validation=GameFile.Validation.VALID,
        )

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"view": "table"},
        )

        game = response.context["object_list"][0]
        self.assertEqual(game.verification_status, "valid")
        self.assertContains(response, ">Verified<")
        self.assertContains(response, 'title="1 valid"')

    def test_platform_catalogue_table_marks_invalid_files(self):
        root = RootFolder.objects.create(
            path="/tmp/preservarr-tests", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="Super Mario World.sfc",
            file_name="Super Mario World.sfc",
            size_bytes=1024,
            validation=GameFile.Validation.INVALID,
        )

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"view": "table"},
        )

        game = response.context["object_list"][0]
        self.assertEqual(game.verification_status, "invalid")
        self.assertContains(response, ">Invalid<")

    def test_platform_catalogue_has_page_jump_and_alphabet(self):
        for index in range(61):
            Game.objects.create(
                title=f"Alpha Game {index:02d}",
                platform=self.platform,
                status=Game.Status.MISSING,
            )

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"view": "table"},
        )

        self.assertEqual(response.context["paginator"].num_pages, 2)
        self.assertContains(response, 'id="page-jump-input"')
        self.assertContains(response, 'max="2"')
        self.assertContains(response, "alphabet-nav")

        alphabet = {
            entry["label"]: entry for entry in response.context["alphabet"]
        }
        self.assertEqual(alphabet["A"]["page"], 1)
        self.assertEqual(alphabet["S"]["page"], 2)
        self.assertIsNone(alphabet["Z"]["page"])
        self.assertTrue(alphabet["A"]["active"])
        self.assertFalse(alphabet["S"]["active"])

        second_page = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"view": "table", "page": 2},
        )
        second_alphabet = {
            entry["label"]: entry
            for entry in second_page.context["alphabet"]
        }
        self.assertTrue(second_alphabet["A"]["active"])
        self.assertTrue(second_alphabet["S"]["active"])
        self.assertFalse(second_alphabet["B"]["active"])

    def test_page_jump_preserves_active_filters(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"status": "owned", "q": "mario", "view": "table"},
        )

        self.assertContains(response, 'name="status" value="owned"')
        self.assertContains(response, 'name="q" value="mario"')
        self.assertContains(response, 'name="view" value="table"')

    def test_monitored_missing_games_are_shown_as_monitored(self):
        self.game.status = Game.Status.MISSING
        self.game.monitored = True
        self.game.save(update_fields=["status", "monitored"])

        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertContains(response, "Monitored")
        self.assertNotContains(response, "Wanted")

        self.game.monitored = False
        self.game.save(update_fields=["monitored"])
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(response, "Missing")

    def test_monitor_toggle_returns_display_status(self):
        self.game.status = Game.Status.MISSING
        self.game.monitored = False
        self.game.save(update_fields=["status", "monitored"])

        response = self.client.post(
            reverse("games:monitor", args=[self.game.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        payload = response.json()
        self.assertTrue(payload["monitored"])
        self.assertEqual(payload["status"], "monitored")
        self.assertEqual(payload["label"], "Monitored")
        self.assertEqual(payload["badge"], "info")

    def test_table_shows_monitoring_toggle(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(response, "data-monitor-toggle")
        self.assertContains(response, "is-monitored")
        self.assertContains(response, reverse("games:monitor", args=[self.game.pk]))

    def test_monitor_toggle_flips_game_and_redirects(self):
        url = reverse("games:monitor", args=[self.game.pk])
        page = reverse("games:platform", args=[self.platform.pk])

        self.client.post(url, {"next": page})
        self.game.refresh_from_db()
        self.assertFalse(self.game.monitored)

        response = self.client.post(url)
        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.game.refresh_from_db()
        self.assertTrue(self.game.monitored)

    def test_monitor_toggle_returns_json_for_ajax(self):
        url = reverse("games:monitor", args=[self.game.pk])
        response = self.client.post(
            url, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["monitored"], False)

    def test_platform_catalogue_remembers_poster_view(self):
        url = reverse("games:platform", args=[self.platform.pk])

        response = self.client.get(url, {"view": "posters"})
        self.assertEqual(response.context["view_mode"], "posters")
        self.assertContains(response, "game-grid")

        other_platform = Platform.objects.create(
            name="Sega Mega Drive", manufacturer="Sega"
        )
        Game.objects.create(
            title="Sonic the Hedgehog", platform=other_platform
        )
        remembered = self.client.get(
            reverse("games:platform", args=[other_platform.pk])
        )
        self.assertEqual(remembered.context["view_mode"], "posters")
        self.assertContains(remembered, "game-grid")

    def test_game_detail(self):
        response = self.client.get(self.game.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Super Mario World")
        self.assertContains(response, "Super Nintendo")
        self.assertEqual(response.content.count(b'class="action-menu"'), 2)
        self.assertNotContains(response, 'class="action-group"')
        self.assertContains(response, 'class="back-link"')
        self.assertNotContains(response, "Back to Super Nintendo</a>")
        self.assertContains(response, 'aria-label="Search actions"')
        self.assertContains(response, 'aria-label="Cover actions"')
        self.assertContains(response, "data-action-menu-toggle")
        self.assertContains(response, "Automatic search")
        self.assertContains(response, "Interactive search")

    @patch("apps.games.views.start_indexer_search")
    def test_game_release_search_starts_an_async_job(self, start_search):
        job = BackgroundJob(
            pk=12,
            kind=BackgroundJob.Kind.SEARCH,
            status=BackgroundJob.Status.QUEUED,
            data={
                "indexers": [
                    {"id": 1, "name": "Internet Archive"},
                    {"id": 2, "name": "MiNERVA"},
                ]
            },
        )
        start_search.return_value = (job, True)

        response = self.client.get(
            reverse("games:releases", args=[self.game.pk])
        )

        self.assertContains(response, "data-release-search")
        self.assertContains(response, "Internet Archive")
        self.assertContains(response, "MiNERVA")
        self.assertContains(
            response,
            reverse(
                "games:release_search_status",
                args=[self.game.pk, 12],
            ),
        )
        start_search.assert_called_once_with(self.game, self.user)

    @patch("apps.games.views.start_indexer_search")
    def test_release_search_start_returns_modal_urls(self, start_search):
        job = BackgroundJob(
            pk=12,
            kind=BackgroundJob.Kind.SEARCH,
            status=BackgroundJob.Status.QUEUED,
            data={"indexers": []},
        )
        start_search.return_value = (job, True)

        response = self.client.get(
            reverse("games:release_search_start", args=[self.game.pk])
        )

        payload = response.json()
        self.assertEqual(payload["job_id"], 12)
        self.assertEqual(
            payload["events_url"],
            reverse(
                "games:release_search_events",
                args=[self.game.pk, 12],
            ),
        )
        self.assertEqual(
            payload["download_url"],
            reverse("games:release_download", args=[self.game.pk]),
        )

    def test_release_search_payload_shares_torrents_with_other_games(self):
        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        other = Game.objects.create(
            title="Another Game", platform=self.platform
        )
        item = DownloadItem.objects.create(
            client=client,
            game=other,
            title="Collection",
            target_file="Another Game.rom",
            external_id="ABC123",
            status=DownloadItem.Status.DOWNLOADING,
            progress=42,
        )
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            platform=self.platform,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            data={"game_id": self.game.pk, "releases": [], "errors": []},
        )

        response = self.client.get(
            reverse(
                "games:release_search_status",
                args=[self.game.pk, job.pk],
            )
        )

        payload = response.json()
        self.assertEqual(payload["existing_downloads"], [])
        torrent = payload["torrent_downloads"][0]
        self.assertEqual(torrent["id"], item.pk)
        self.assertEqual(torrent["hash"], "abc123")
        self.assertEqual(torrent["status"], "downloading")
        self.assertEqual(torrent["progress"], 42)
        self.assertEqual(torrent["game"], "Another Game")

    def test_release_search_status_returns_partial_results(self):
        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        DownloadItem.objects.create(
            client=client,
            game=self.game,
            title="Super Mario World (USA).zip",
            target_file="Super Mario World (USA).zip",
            status=DownloadItem.Status.QUEUED,
        )
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            platform=self.platform,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            message="Searching…",
            progress_current=1,
            progress_total=2,
            data={
                "game_id": self.game.pk,
                "current": "MiNERVA",
                "statuses": {"1": "done", "2": "checking"},
                "releases": [
                    {
                        "indexer_id": 1,
                        "indexer_name": "Internet Archive",
                        "title": "Super Mario World (USA).sfc",
                        "url": "https://archive.org/download/item/game.sfc",
                        "filename": "Super Mario World (USA).sfc",
                        "size": 1024,
                        "protocol": "direct",
                    }
                ],
                "errors": [],
            },
        )

        response = self.client.get(
            reverse(
                "games:release_search_status",
                args=[self.game.pk, job.pk],
            )
        )

        payload = response.json()
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["current"], "MiNERVA")
        self.assertEqual(len(payload["releases"]), 1)
        self.assertEqual(payload["statuses"]["2"], "checking")
        self.assertEqual(
            payload["existing_download"]["status"], "queued"
        )
        self.assertEqual(
            payload["existing_download"]["target_file"],
            "Super Mario World (USA).zip",
        )

        streamed = self.client.get(
            reverse(
                "games:release_search_events",
                args=[self.game.pk, job.pk],
            )
        )
        self.assertEqual(
            streamed["Content-Type"], "text/event-stream"
        )
        iterator = iter(streamed.streaming_content)
        payload = b""
        try:
            for _chunk in range(2):
                payload += next(iterator)
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()
        self.assertIn(b"event: snapshot", payload)
        self.assertIn(b"MiNERVA", payload)

    @patch("apps.core.tasks.start_game_download")
    def test_release_download_queues_a_job(self, start_download):
        indexer = Indexer.objects.create(
            name="Internet Archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )
        url = "https://archive.org/download/item/Super%20Mario%20World.sfc"
        start_download.return_value = (None, True)

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {"indexer_id": indexer.pk, "url": url, "size": "524288"},
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start_download.assert_called_once()
        game, release, user = start_download.call_args.args
        self.assertEqual(game, self.game)
        self.assertEqual(release.url, url)
        self.assertEqual(release.filename, "Super Mario World.sfc")
        self.assertEqual(release.size, 524288)
        self.assertEqual(user, self.user)

    @patch("apps.core.tasks.start_game_download")
    def test_release_download_ajax_returns_json(self, start_download):
        indexer = Indexer.objects.create(
            name="Internet Archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )
        start_download.return_value = (None, True)

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": indexer.pk,
                "url": (
                    "https://archive.org/download/item/"
                    "Super%20Mario%20World.sfc"
                ),
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertIn("Download queued", response.json()["message"])

    @patch("apps.core.tasks.start_torrent_download")
    def test_torrent_release_is_queued_for_selective_download(self, start):
        client = DownloadClient.objects.create(
            name="qBittorrent",
            host="localhost",
            port=8080,
            category="preservarr",
        )
        indexer = Indexer.objects.create(
            name="MiNERVA test",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        magnet = "magnet:?xt=urn:btih:0123456789abcdef"

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": indexer.pk,
                "url": magnet,
                "title": "Super Mario World (USA).zip",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_called_once()
        game, release, selected_client, user = start.call_args.args
        self.assertEqual(game, self.game)
        self.assertEqual(release.url, magnet)
        self.assertEqual(release.filename, "Super Mario World (USA).zip")
        self.assertEqual(selected_client, client)
        self.assertEqual(user, self.user)

    @patch("apps.core.tasks.start_torrent_download")
    def test_duplicate_torrent_download_is_blocked(self, start):
        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        DownloadItem.objects.create(
            client=client,
            game=self.game,
            title="Super Mario World (USA).zip",
            external_id="abcdef",
            status=DownloadItem.Status.QUEUED,
        )
        indexer = Indexer.objects.create(
            name="Duplicate torrent indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": indexer.pk,
                "url": "magnet:?xt=urn:btih:abcdef",
                "title": "Super Mario World (USA).zip",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_not_called()

    @patch("apps.core.tasks.start_torrent_download")
    def test_different_torrent_release_is_allowed(self, start):
        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        DownloadItem.objects.create(
            client=client,
            game=self.game,
            title="Super Mario World (USA).zip",
            external_id="abcdef",
            status=DownloadItem.Status.QUEUED,
        )
        indexer = Indexer.objects.create(
            name="Another torrent indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": indexer.pk,
                "url": "magnet:?xt=urn:btih:fedcba",
                "title": "Super Mario World (Europe).zip",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_called_once()

    @patch("apps.core.tasks.start_torrent_download")
    def test_same_torrent_can_be_reused_for_another_file(self, start):
        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        DownloadItem.objects.create(
            client=client,
            game=self.game,
            title="Super Mario World (USA).zip",
            target_file="Super Mario World (USA).zip",
            external_id="abcdef",
            status=DownloadItem.Status.QUEUED,
        )
        indexer = Indexer.objects.create(
            name="Reusable torrent indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": indexer.pk,
                "url": "magnet:?xt=urn:btih:abcdef",
                "title": "Super Mario World (Europe).zip",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_called_once()
        self.assertTrue(start.call_args.kwargs["reuse"])

    @patch("apps.games.views.start_indexer_search")
    def test_auto_search_queues_game_search(self, start):
        start.return_value = (None, True)

        response = self.client.post(
            reverse("games:auto_search", args=[self.game.pk])
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_called_once_with(self.game, self.user, auto=True)

    @patch("apps.games.views.start_platform_auto_search")
    def test_platform_auto_search_queues_platform_job(self, start):
        start.return_value = (None, True)

        response = self.client.post(
            reverse(
                "games:platform_auto_search", args=[self.platform.pk]
            )
        )

        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        start.assert_called_once_with(self.platform, self.user)

    def test_platform_table_shows_search_actions(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertContains(
            response, reverse("games:auto_search", args=[self.game.pk])
        )
        self.assertContains(
            response,
            reverse("games:release_search_start", args=[self.game.pk]),
        )

    @patch("apps.core.tasks.start_torrent_download")
    def test_same_torrent_from_another_game_is_reused(self, start):
        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        other_game = Game.objects.create(
            title="Other Game", platform=self.platform
        )
        DownloadItem.objects.create(
            client=client,
            game=other_game,
            title="Other Game.zip",
            target_file="Other Game.zip",
            external_id="abcdef",
            status=DownloadItem.Status.COMPLETED,
        )
        indexer = Indexer.objects.create(
            name="Shared torrent indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )

        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": indexer.pk,
                "url": "magnet:?xt=urn:btih:abcdef",
                "title": "Super Mario World (USA).zip",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_called_once()
        self.assertTrue(start.call_args.kwargs["reuse"])

    def test_find_download_is_disabled_when_game_has_files(self):
        root = RootFolder.objects.create(
            path="/tmp/preservarr-tests", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="Super Mario World.sfc",
            file_name="Super Mario World.sfc",
            size_bytes=1024,
            validation=GameFile.Validation.VALID,
        )

        response = self.client.get(self.game.get_absolute_url())

        self.assertContains(
            response,
            'disabled title="This game already has files in the library"',
        )
        self.assertContains(response, "already has files in the library")
        self.assertNotContains(response, "<th>Primary</th>")
        self.assertContains(response, "Delete file")
        self.assertContains(response, "data-file-delete-modal")
        self.assertContains(response, "data-file-delete-open")
        self.assertNotContains(response, "data-confirm")
        self.assertNotContains(response, "table-action-head")
        self.assertNotContains(
            response, reverse("games:releases", args=[self.game.pk])
        )

    def test_game_file_can_be_deleted_from_disk(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root_path = Path(temporary.name)
        rom_path = root_path / "Super Mario World.sfc"
        rom_path.write_bytes(b"rom")
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        game_file = GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path=rom_path.name,
            file_name=rom_path.name,
            size_bytes=3,
            validation=GameFile.Validation.VALID,
        )
        self.game.status = Game.Status.OWNED
        self.game.save(update_fields=["status"])

        response = self.client.post(
            reverse(
                "games:file_delete",
                args=[self.game.pk, game_file.pk],
            )
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        self.assertFalse(rom_path.exists())
        self.assertFalse(
            GameFile.objects.filter(pk=game_file.pk).exists()
        )
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.MISSING)
        filtered = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"status": "unverified"},
        )
        self.assertNotContains(filtered, self.game.title)

    def test_bulk_monitor_updates_selected_games(self):
        other = Game.objects.create(
            title="Monitor Other", platform=self.platform, monitored=False
        )
        self.game.monitored = False
        self.game.save(update_fields=["monitored"])
        target = reverse("games:platform", args=[self.platform.pk])

        response = self.client.post(
            reverse("games:bulk_monitor"),
            {
                "ids": [self.game.pk, other.pk],
                "monitor": "1",
                "next": target,
            },
        )

        self.assertRedirects(response, target)
        self.game.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(self.game.monitored)
        self.assertTrue(other.monitored)

    def test_bulk_status_can_ignore_games(self):
        other = Game.objects.create(
            title="Ignore Other", platform=self.platform
        )
        target = reverse("games:platform", args=[self.platform.pk])

        response = self.client.post(
            reverse("games:bulk_status"),
            {
                "ids": [self.game.pk, other.pk],
                "status": Game.Status.IGNORED,
                "next": target,
            },
        )

        self.assertRedirects(response, target)
        self.game.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.IGNORED)
        self.assertEqual(other.status, Game.Status.IGNORED)
        self.assertFalse(self.game.monitored)

    def test_bulk_delete_files_keeps_game_entries(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root_path = Path(temporary.name)
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        first_path = root_path / "first.sfc"
        second_path = root_path / "second.sfc"
        first_path.write_bytes(b"one")
        second_path.write_bytes(b"two")
        for path in (first_path, second_path):
            GameFile.objects.create(
                root=root,
                game=self.game,
                relative_path=path.name,
                file_name=path.name,
                validation=GameFile.Validation.INVALID,
            )
        self.game.status = Game.Status.OWNED
        self.game.save(update_fields=["status"])
        target = reverse("games:platform", args=[self.platform.pk])

        response = self.client.post(
            reverse("games:bulk_delete_files"),
            {"ids": [self.game.pk], "next": target},
        )

        self.assertRedirects(response, target)
        self.assertFalse(first_path.exists())
        self.assertFalse(second_path.exists())
        self.assertFalse(GameFile.objects.filter(game=self.game).exists())
        self.game.refresh_from_db()
        self.assertTrue(Game.objects.filter(pk=self.game.pk).exists())
        self.assertEqual(self.game.status, Game.Status.MISSING)

    def test_bulk_delete_files_uses_a_modal(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertContains(response, "data-games-bulk-files-modal")
        self.assertContains(response, "data-games-bulk-files-open")
        self.assertNotContains(response, "return confirm(")

    def test_platform_games_supports_per_page_selector(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk]),
            {"per_page": "30"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].paginator.per_page, 30)
        self.assertContains(response, "Per page")

    def test_bulk_delete_games_can_delete_linked_files(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root_path = Path(temporary.name)
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        path = root_path / "delete-me.sfc"
        path.write_bytes(b"rom")
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path=path.name,
            file_name=path.name,
            validation=GameFile.Validation.VALID,
        )
        target = reverse("games:platform", args=[self.platform.pk])

        response = self.client.post(
            reverse("games:bulk_delete"),
            {
                "ids": [self.game.pk],
                "delete_files": "1",
                "next": target,
            },
            follow=True,
        )

        self.assertRedirects(response, target)
        self.assertFalse(path.exists())
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())
        self.assertContains(response, "Deleted 1 files from disk")

    def test_delete_game_can_delete_linked_file(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root_path = Path(temporary.name)
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        path = root_path / "single-delete.sfc"
        path.write_bytes(b"rom")
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path=path.name,
            file_name=path.name,
            validation=GameFile.Validation.VALID,
        )

        response = self.client.post(
            reverse("games:delete", args=[self.game.pk]),
            {"delete_files": "1"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(path.exists())
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())
        self.assertContains(response, "Deleted 1 files from disk")

    def test_delete_modals_offer_file_deletion_checkbox(self):
        platform_response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(
            platform_response, 'name="delete_files"'
        )
        self.assertContains(
            platform_response, "Also delete ROM files from disk"
        )
        detail_response = self.client.get(
            reverse("games:detail", args=[self.game.pk])
        )
        self.assertContains(detail_response, 'name="delete_files"')
        self.assertContains(
            detail_response, "Also delete ROM files from disk"
        )

    def test_bulk_delete_games_returns_to_the_platform(self):
        other = Game.objects.create(
            title="Bulk Other", platform=self.platform
        )
        target = reverse("games:platform", args=[self.platform.pk])

        response = self.client.post(
            reverse("games:bulk_delete"),
            {"ids": [self.game.pk, other.pk], "next": target},
        )

        self.assertRedirects(response, target)
        self.assertFalse(
            Game.objects.filter(pk__in=[self.game.pk, other.pk]).exists()
        )

    def test_delete_game(self):
        response = self.client.post(reverse("games:delete", args=[self.game.pk]))
        self.assertRedirects(
            response,
            reverse("games:platform", args=[self.platform.pk]),
        )
        self.assertFalse(Game.objects.filter(pk=self.game.pk).exists())
        from apps.games.models import ExcludedGame

        self.assertTrue(
            ExcludedGame.objects.filter(
                platform=self.platform, title=self.game.title
            ).exists()
        )

    def test_bulk_delete_games_are_excluded(self):
        from apps.games.models import ExcludedGame

        other = Game.objects.create(
            title="Bulk Excluded", platform=self.platform
        )
        self.client.post(
            reverse("games:bulk_delete"),
            {"ids": [self.game.pk, other.pk]},
        )
        self.assertEqual(
            set(
                ExcludedGame.objects.filter(
                    platform=self.platform
                ).values_list("title", flat=True)
            ),
            {self.game.title, other.title},
        )

    def test_deleted_games_page_lists_and_restores_exclusions(self):
        from apps.games.models import ExcludedGame

        ExcludedGame.objects.create(
            platform=self.platform, title=self.game.title
        )
        self.game.delete()
        response = self.client.get(
            reverse("games:excluded", args=[self.platform.pk])
        )
        self.assertContains(response, "Super Mario World")

        excluded = ExcludedGame.objects.get(platform=self.platform)
        response = self.client.post(
            reverse(
                "games:excluded_restore",
                args=[self.platform.pk, excluded.pk],
            )
        )
        self.assertRedirects(
            response,
            reverse("games:excluded", args=[self.platform.pk]),
        )
        self.assertFalse(ExcludedGame.objects.filter(pk=excluded.pk).exists())

    @patch("apps.games.views.start_library_scan")
    def test_platform_refresh_button_scans_disk(self, start_scan):
        from apps.core.models import BackgroundJob

        start_scan.return_value = (
            BackgroundJob(kind=BackgroundJob.Kind.SCAN),
            True,
        )

        response = self.client.post(
            reverse("games:platform_scan", args=[self.platform.pk])
        )

        self.assertRedirects(response, reverse("games:platform", args=[self.platform.pk]))
        start_scan.assert_called_once_with(
            self.platform, self.user, full=False
        )

    @patch("apps.games.views.start_library_scan")
    def test_platform_full_scan_reverifies_files(self, start_scan):
        from apps.core.models import BackgroundJob

        start_scan.return_value = (
            BackgroundJob(kind=BackgroundJob.Kind.SCAN),
            True,
        )

        response = self.client.post(
            reverse("games:platform_scan", args=[self.platform.pk]),
            {"full": "1"},
        )

        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        start_scan.assert_called_once_with(
            self.platform, self.user, full=True
        )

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
        self.media_root = Path(tempfile.mkdtemp(prefix="preservarr-covers-"))
        self.media_override = override_settings(MEDIA_ROOT=self.media_root)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        self.platform = Platform.objects.get(slug="snes")
        self.game = Game.objects.create(
            title="Super Mario World",
            platform=self.platform,
            region=Game.Region.USA,
        )

    def fake_image(self):
        buffer = io.BytesIO()
        image = Image.effect_noise((400, 400), 100).convert("RGB")
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def fake_download(self, url):
        if "Demo" in url:
            raise ValueError("broken image")
        return self.fake_image(), "image/png"

    def store_existing_cover(self, game, relative="covers/snes/existing.png"):
        target = self.media_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.fake_image())
        game.cover_path = relative
        game.save(update_fields=["cover_path"])

    @patch(
        "apps.games.covers._fetch_index",
        return_value=(
            "Super Mario World (Europe).png",
            "Super Mario World (USA).png",
            "Super Mario World 2 - Yoshi's Island (USA).png",
        ),
    )
    @patch("apps.games.covers._download_bytes")
    def test_fetch_cover_for_game(self, download, fetch_index):
        download.side_effect = self.fake_download
        self.assertTrue(covers.fetch_cover_for_game(self.game))
        self.game.refresh_from_db()
        self.assertTrue(self.game.cover_path.startswith("covers/snes/"))
        self.assertTrue(self.game.cover_path.endswith(".webp"))
        self.assertTrue((self.media_root / self.game.cover_path).is_file())
        with Image.open(self.media_root / self.game.cover_path) as image:
            self.assertEqual(image.format, "WEBP")
        self.assertTrue(self.game.cover_url.startswith("/media/covers/snes/"))
        fetch_index.assert_called_once()

    @patch(
        "apps.games.covers._fetch_index",
        return_value=("Chrono Trigger (USA).png",),
    )
    @patch("apps.games.covers._download_bytes")
    def test_fetch_skips_existing_cover(self, download, fetch_index):
        self.store_existing_cover(self.game)

        self.assertFalse(covers.fetch_cover_for_game(self.game))
        fetch_index.assert_not_called()
        download.assert_not_called()

    @patch(
        "apps.games.covers._fetch_index",
        return_value=(
            "Super Mario World (USA).png",
            "F-Zero (USA).png",
        ),
    )
    @patch("apps.games.covers._download_bytes")
    def test_update_platform_covers_only_missing(self, download, fetch_index):
        download.side_effect = self.fake_download
        existing = Game.objects.create(
            title="F-Zero",
            platform=self.platform,
        )
        self.store_existing_cover(existing)
        existing_path = existing.cover_path

        result = covers.update_platform_covers(self.platform)

        self.assertEqual(result["error"], None)
        self.assertEqual(result["updated"], 1)
        self.game.refresh_from_db()
        existing.refresh_from_db()
        self.assertTrue((self.media_root / self.game.cover_path).is_file())
        self.assertEqual(existing.cover_path, existing_path)
        fetch_index.assert_called_once()

    @patch(
        "apps.games.covers._fetch_index",
        return_value=("Super Mario World (USA).png",),
    )
    @patch("apps.games.covers._download_bytes")
    def test_update_platform_covers_stops_when_cancelled(
        self, download, fetch_index
    ):
        result = covers.update_platform_covers(
            self.platform, cancel_check=lambda: True
        )

        self.assertEqual(result["error"], "cancelled")
        self.assertEqual(result["updated"], 0)
        download.assert_not_called()

    @patch("apps.games.covers._download_bytes")
    def test_localize_external_covers_in_bulk(self, download):
        download.side_effect = self.fake_download
        self.game.cover_remote_url = (
            "https://example.com/legacy-super-mario-world.png"
        )
        self.game.save(update_fields=["cover_remote_url"])

        result = covers.localize_external_covers([self.game])

        self.game.refresh_from_db()
        self.assertEqual(result["updated"], 1)
        self.assertEqual(self.game.cover_remote_url, "")
        self.assertTrue(self.game.cover_path.startswith("covers/snes/"))
        self.assertTrue((self.media_root / self.game.cover_path).is_file())

    def test_convert_existing_covers_to_webp(self):
        self.store_existing_cover(self.game)
        old_path = self.game.cover_path

        result = covers.convert_covers_to_webp([self.game])

        self.game.refresh_from_db()
        self.assertEqual(result["converted"], 1)
        self.assertTrue(self.game.cover_path.endswith(".webp"))
        self.assertFalse((self.media_root / old_path).exists())
        self.assertTrue((self.media_root / self.game.cover_path).is_file())
        with Image.open(self.media_root / self.game.cover_path) as image:
            self.assertEqual(image.format, "WEBP")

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
    @patch("apps.games.covers._download_bytes")
    @patch(
        "apps.games.covers._fetch_index",
        return_value=(
            "Super Mario World (USA) (Demo).png",
            "Super Mario World (USA).png",
        ),
    )
    def test_fetch_skips_broken_image(self, fetch_index, download):
        download.side_effect = self.fake_download
        self.assertTrue(covers.fetch_cover_for_game(self.game))
        self.game.refresh_from_db()
        self.assertTrue(self.game.cover_path.endswith(".webp"))
        self.assertTrue((self.media_root / self.game.cover_path).is_file())
        with Image.open(self.media_root / self.game.cover_path) as image:
            self.assertEqual(image.format, "WEBP")


class CoverValidationTests(TestCase):
    class Headers(dict):
        def __init__(self, content_type):
            super().__init__()
            self.content_type = content_type

        def get_content_type(self):
            return self.content_type

    class Response:
        def __init__(self, data, content_type):
            self.data = data
            self.headers = CoverValidationTests.Headers(content_type)
            self.position = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return None

        def read(self, size=-1):
            if size is None or size < 0:
                chunk = self.data[self.position :]
                self.position = len(self.data)
                return chunk
            chunk = self.data[self.position : self.position + size]
            self.position += len(chunk)
            return chunk

    @override_settings(
        PRESERVARR_MAX_COVER_BYTES=100,
        PRESERVARR_VALIDATE_COVERS=True,
    )
    def test_cover_download_enforces_size_limit(self):
        from apps.core.outbound import UnsafeURLError

        response = self.Response(b"x" * 200, "image/png")
        with patch("apps.games.covers.urlopen", return_value=response):
            with self.assertRaises(UnsafeURLError):
                covers._download_bytes("https://example.com/cover.png")

    @override_settings(PRESERVARR_VALIDATE_COVERS=True)
    def test_cover_download_rejects_non_image_mime(self):
        data = b"\x89PNG\r\n\x1a\n" + b"x" * 2000
        response = self.Response(data, "text/html")
        with patch("apps.games.covers.urlopen", return_value=response):
            with self.assertRaises(ValueError):
                covers._download_bytes("https://example.com/cover.png")

    @override_settings(PRESERVARR_MAX_COVER_PIXELS=10_000)
    def test_cover_conversion_enforces_pixel_limit(self):
        buffer = io.BytesIO()
        Image.effect_noise((400, 400), 100).convert("RGB").save(
            buffer, format="PNG"
        )
        with self.assertRaises(ValueError):
            covers._to_webp(buffer.getvalue())


class PlatformRenameTests(TestCase):
    def setUp(self):
        from apps.library.models import RootFolder

        self.user = get_user_model().objects.create_user(
            username="rename-tester", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.create(name="Rename Platform")
        self.root_dir = Path(tempfile.mkdtemp(prefix="preservarr-rename-"))
        self.addCleanup(shutil.rmtree, self.root_dir, ignore_errors=True)
        self.root = RootFolder.objects.create(
            path=str(self.root_dir), platform=self.platform
        )
        self.game = Game.objects.create(
            title="Super Mario World (USA)",
            platform=self.platform,
            status=Game.Status.OWNED,
        )

    def create_file(self, relative_path, content="rom"):
        from apps.library.models import GameFile

        path = self.root_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path=relative_path,
            file_name=path.name,
            extension=path.suffix,
        )

    def test_platform_page_exposes_preview_button(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(response, "Preview renaming")
        self.assertContains(response, "Filter by status")
        self.assertContains(response, "data-rename-filter")
        self.assertContains(response, "data-rename-progress")
        self.assertContains(
            response,
            reverse("games:platform_rename_preview", args=[self.platform.pk]),
        )

    def test_preview_lists_current_and_target_names(self):
        self.create_file("Mario World.sfc")

        response = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["counts"]["rename"], 1)
        item = data["items"][0]
        self.assertEqual(item["current"], "Mario World.sfc")
        self.assertEqual(item["target"], "Super Mario World (USA).sfc")
        self.assertEqual(item["status"], "rename")

    def test_preview_uses_the_original_dat_rom_name(self):
        from apps.dats.models import DatFile, DatGame

        dat = DatFile.objects.create(
            platform=self.platform, name="Nintendo - SNES"
        )
        DatGame.objects.create(
            dat=dat,
            name="Super Mario World (USA)",
            rom_name="Super Mario World (USA) (Rev 1).sfc",
            crc="F725AEC6",
        )
        self.game.title = "Super Mario World"
        self.game.save()
        game_file = self.create_file("Mario World.sfc")
        game_file.crc32 = "f725aec6"
        game_file.save(update_fields=["crc32"])

        data = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        ).json()

        self.assertEqual(
            data["items"][0]["target"],
            "Super Mario World (USA) (Rev 1).sfc",
        )

    def test_preview_matches_the_dat_name_without_a_crc(self):
        from apps.dats.models import DatFile, DatGame

        dat = DatFile.objects.create(
            platform=self.platform, name="Nintendo - SNES"
        )
        DatGame.objects.create(
            dat=dat,
            name="Super Mario World (USA)",
            rom_name="Super Mario World (USA) (Rev 1).sfc",
            crc="F725AEC6",
        )
        self.game.title = "Super Mario World"
        self.game.save()
        self.create_file("Mario World.sfc")

        data = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        ).json()

        self.assertEqual(
            data["items"][0]["target"],
            "Super Mario World (USA) (Rev 1).sfc",
        )

    def test_apply_renames_files_and_updates_the_index(self):
        game_file = self.create_file("Mario World.sfc")

        response = self.client.post(
            reverse("games:platform_rename", args=[self.platform.pk])
        )

        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.assertFalse((self.root_dir / "Mario World.sfc").exists())
        self.assertTrue(
            (self.root_dir / "Super Mario World (USA).sfc").is_file()
        )
        game_file.refresh_from_db()
        self.assertEqual(
            game_file.relative_path, "Super Mario World (USA).sfc"
        )
        self.assertEqual(game_file.file_name, "Super Mario World (USA).sfc")
        from apps.core.models import ImportItem

        renamed = ImportItem.objects.get(status=ImportItem.Status.RENAMED)
        self.assertTrue(renamed.path.endswith("Mario World.sfc"))
        self.assertTrue(
            renamed.destination.endswith("Super Mario World (USA).sfc")
        )
        self.assertEqual(renamed.game, self.game.title)
        self.assertEqual(renamed.platform, self.platform.name)

    def test_apply_streams_progress_events(self):
        self.create_file("Mario World.sfc")

        response = self.client.post(
            reverse("games:platform_rename", args=[self.platform.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/x-ndjson")
        self.assertEqual(response["X-Accel-Buffering"], "no")
        body = b"".join(response.streaming_content).decode()
        events = [
            json.loads(line) for line in body.splitlines() if line.strip()
        ]
        self.assertEqual(events[0]["event"], "preparing")
        self.assertEqual(events[1]["event"], "start")
        self.assertEqual(events[1]["total_files"], 1)
        self.assertEqual(events[2]["event"], "progress")
        self.assertEqual(events[2]["done"], 1)
        self.assertEqual(events[2]["total"], 1)
        self.assertEqual(events[2]["file"], "Mario World.sfc")
        self.assertEqual(events[-1]["event"], "done")
        self.assertEqual(events[-1]["renamed"], 1)
        self.assertEqual(events[-1]["skipped"], 0)
        self.assertEqual(events[-1]["failed"], 0)
        self.assertTrue(
            (self.root_dir / "Super Mario World (USA).sfc").is_file()
        )
        self.assertFalse((self.root_dir / "Mario World.sfc").exists())

    def test_preview_keeps_the_original_folder(self):
        self.create_file("usa/Mario World.sfc")

        data = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        ).json()

        self.assertEqual(
            data["items"][0]["target"], "usa/Super Mario World (USA).sfc"
        )

    def test_already_correct_files_are_unchanged(self):
        self.create_file("Super Mario World (USA).sfc")

        data = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        ).json()

        self.assertEqual(data["counts"]["rename"], 0)
        self.assertEqual(data["counts"]["unchanged"], 1)
        self.assertEqual(data["items"][0]["status"], "unchanged")

    def test_existing_target_is_a_conflict_and_is_not_overwritten(self):
        game_file = self.create_file("Mario World.sfc")
        (self.root_dir / "Super Mario World (USA).sfc").write_text("other")

        data = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        ).json()

        self.assertEqual(data["counts"]["conflict"], 1)
        self.assertEqual(data["items"][0]["status"], "conflict")

        self.client.post(reverse("games:platform_rename", args=[self.platform.pk]))
        self.assertTrue((self.root_dir / "Mario World.sfc").exists())
        self.assertEqual(
            (self.root_dir / "Super Mario World (USA).sfc").read_text(), "other"
        )
        game_file.refresh_from_db()
        self.assertEqual(game_file.relative_path, "Mario World.sfc")

    def test_missing_source_file_is_reported(self):
        from apps.library.models import GameFile

        GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path="Gone.sfc",
            file_name="Gone.sfc",
            extension=".sfc",
        )

        data = self.client.get(
            reverse("games:platform_rename_preview", args=[self.platform.pk])
        ).json()

        self.assertEqual(data["counts"]["missing"], 1)
        self.assertEqual(data["items"][0]["status"], "missing")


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

    def test_1g1r_excludes_regions_outside_priority_with_version_grouping(self):
        from apps.core.models import AppSetting
        from apps.games.regions import filtered_game_ids

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_enabled = True
        app_settings.one_game_one_rom_regions = [
            "spain",
            "europe",
            "world",
            "usa",
        ]
        app_settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        self.platform.group_variants = True
        self.platform.group_game_versions = True
        self.platform.use_global_one_game_one_rom = True
        self.platform.save(
            update_fields=[
                "group_variants",
                "group_game_versions",
                "use_global_one_game_one_rom",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        for region in (
            Game.Region.SPAIN,
            Game.Region.EUROPE,
            Game.Region.WORLD,
            Game.Region.USA,
            Game.Region.JAPAN,
            Game.Region.FRANCE,
            Game.Region.ITALY,
            Game.Region.BRAZIL,
            Game.Region.KOREA,
            Game.Region.AUSTRALIA,
        ):
            Game.objects.create(
                title=f"Game {region}", platform=self.platform, region=region
            )

        allowed = set(filtered_game_ids(self.platform))
        regions = set(
            Game.objects.filter(pk__in=allowed).values_list(
                "region", flat=True
            )
        )

        self.assertEqual(
            regions, {"spain", "europe", "world", "usa"}
        )

    def test_one_game_one_rom_prunes_stored_games(self):
        from apps.core.models import AppSetting
        from apps.games.regions import apply_one_game_one_rom

        self.platform.group_game_versions = False
        self.platform.save(update_fields=["group_game_versions"])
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

        removed = apply_one_game_one_rom(self.platform)

        # 1G1R selects Spain and removes the other regional variants,
        # including the World demo game outside the priority list.
        self.assertEqual(removed, 3)
        self.assertEqual(
            list(
                Game.objects.filter(platform=self.platform).values_list(
                    "title", flat=True
                )
            ),
            ["Same Game (Spain)"],
        )

    def test_platform_region_override_prunes_stored_games(self):
        from apps.core.models import AppSetting
        from apps.games.regions import apply_one_game_one_rom

        self.platform.group_game_versions = False
        self.platform.save(update_fields=["group_game_versions"])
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

        apply_one_game_one_rom(self.platform)

        self.assertEqual(
            list(
                Game.objects.filter(platform=self.platform).values_list(
                    "title", flat=True
                )
            ),
            ["Override Game (USA)"],
        )

    def test_owned_region_wins_over_higher_priority_missing_region(self):
        from apps.core.models import AppSetting
        from apps.games.regions import filtered_game_ids
        from apps.library.models import GameFile, RootFolder

        self.platform.group_variants = True
        self.platform.group_game_versions = False
        self.platform.use_global_one_game_one_rom = True
        self.platform.save(
            update_fields=[
                "group_variants",
                "group_game_versions",
                "use_global_one_game_one_rom",
            ]
        )
        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_enabled = True
        app_settings.one_game_one_rom_regions = ["usa", "europe"]
        app_settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        europe = Game.objects.create(
            title="Owned Variant (Europe)",
            platform=self.platform,
            region=Game.Region.EUROPE,
            variant_group="Owned Variant",
        )
        usa = Game.objects.create(
            title="Owned Variant (USA)",
            platform=self.platform,
            region=Game.Region.USA,
            variant_group="Owned Variant",
        )
        root = RootFolder.objects.create(path="/tmp/owned-region")
        GameFile.objects.create(
            root=root,
            game=europe,
            relative_path="Owned Variant (Europe).sfc",
            file_name="Owned Variant (Europe).sfc",
        )

        allowed = set(filtered_game_ids(self.platform))

        self.assertIn(europe.pk, allowed)
        self.assertNotIn(usa.pk, allowed)

    def test_version_grouping_merges_owned_revision_from_other_region(self):
        from apps.core.models import AppSetting
        from apps.games.regions import filtered_game_ids
        from apps.library.models import GameFile, RootFolder

        self.platform.group_variants = True
        self.platform.group_game_versions = True
        self.platform.use_global_one_game_one_rom = True
        self.platform.save(
            update_fields=[
                "group_variants",
                "group_game_versions",
                "use_global_one_game_one_rom",
            ]
        )
        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_enabled = True
        app_settings.one_game_one_rom_regions = ["usa", "europe"]
        app_settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        europe = Game.objects.create(
            title="Version Variant (Europe) (Proto 1)",
            platform=self.platform,
            region=Game.Region.EUROPE,
        )
        usa = Game.objects.create(
            title="Version Variant (USA) (Proto 3)",
            platform=self.platform,
            region=Game.Region.USA,
        )
        root = RootFolder.objects.create(path="/tmp/owned-version")
        GameFile.objects.create(
            root=root,
            game=europe,
            relative_path="Version Variant (Europe) (Proto 1).sfc",
            file_name="Version Variant (Europe) (Proto 1).sfc",
        )

        allowed = set(filtered_game_ids(self.platform))

        self.assertIn(europe.pk, allowed)
        self.assertNotIn(usa.pk, allowed)

    def test_games_with_files_are_never_pruned(self):
        from apps.core.models import AppSetting
        from apps.games.regions import apply_one_game_one_rom
        from apps.library.models import GameFile, RootFolder

        self.platform.group_game_versions = False
        self.platform.save(update_fields=["group_game_versions"])
        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_regions = ["spain"]
        app_settings.save(update_fields=["one_game_one_rom_regions"])
        owned = Game.objects.create(
            title="Owned Game (USA)",
            platform=self.platform,
            variant_group="Owned Game",
        )
        root = RootFolder.objects.create(path="/tmp/preservarr-roots")
        GameFile.objects.create(
            root=root,
            game=owned,
            relative_path="Owned Game (USA).sfc",
            file_name="Owned Game (USA).sfc",
        )
        Game.objects.create(
            title="Owned Game (Spain)",
            platform=self.platform,
            region=Game.Region.SPAIN,
            variant_group="Owned Game",
        )

        removed = apply_one_game_one_rom(self.platform)

        # The World demo game is outside the priority list and is removed.
        self.assertEqual(removed, 1)
        self.assertTrue(Game.objects.filter(pk=owned.pk).exists())

    def test_version_grouping_prunes_prototypes_without_1g1r(self):
        from apps.core.models import AppSetting
        from apps.games.regions import apply_game_filters

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_enabled = False
        app_settings.save(update_fields=["one_game_one_rom_enabled"])
        self.platform.group_game_versions = True
        self.platform.save(update_fields=["group_game_versions"])
        for title in (
            "Same Game (USA) (Proto 1)",
            "Same Game (USA) (Proto 2)",
            "Same Game (USA) (Proto 3)",
            "Same Game (Europe) (Proto 1)",
        ):
            Game.objects.create(title=title, platform=self.platform)

        removed = apply_game_filters(self.platform)

        self.assertEqual(removed, 2)
        self.assertEqual(
            set(
                Game.objects.filter(platform=self.platform).values_list(
                    "title", flat=True
                )
            ),
            {
                "Super Mario World",
                "Same Game (USA) (Proto 3)",
                "Same Game (Europe) (Proto 1)",
            },
        )

    def test_disabling_platform_grouping_keeps_every_game(self):
        from apps.core.models import AppSetting
        from apps.games.regions import apply_one_game_one_rom

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_regions = ["spain"]
        app_settings.save(update_fields=["one_game_one_rom_regions"])
        self.platform.group_variants = False
        self.platform.save(update_fields=["group_variants"])
        Game.objects.create(
            title="Same Game (Europe)",
            platform=self.platform,
            variant_group="Same Game",
        )
        Game.objects.create(
            title="Same Game (USA)",
            platform=self.platform,
            variant_group="Same Game",
        )

        self.assertEqual(apply_one_game_one_rom(self.platform), 0)
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 3
        )

    def test_disabling_hard_filter_keeps_every_game(self):
        from apps.core.models import AppSetting
        from apps.games.regions import apply_one_game_one_rom

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_enabled = False
        app_settings.save(update_fields=["one_game_one_rom_enabled"])
        Game.objects.create(
            title="Same Game (Europe)",
            platform=self.platform,
            variant_group="Same Game",
        )

        self.assertEqual(apply_one_game_one_rom(self.platform), 0)
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)

    def test_release_selector_is_gone(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertNotContains(response, "All releases")
        self.assertNotContains(response, "variants=all")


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
            self.platform,
            only_missing=False,
            verify_existing=True,
            progress=ANY,
            cancel_check=ANY,
            skip_ids=set(),
            on_game=ANY,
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

    @patch("apps.core.tasks.ensure_cover_worker")
    def test_start_is_idempotent_while_queued(self, ensure_worker):
        from apps.core.tasks import start_cover_update

        self.job.delete()
        job, started = start_cover_update(self.platform, self.user)
        self.assertTrue(started)
        self.assertEqual(job.status, "queued")
        ensure_worker.assert_called_once()

        existing, started_again = start_cover_update(self.platform, self.user)
        self.assertFalse(started_again)
        self.assertEqual(existing.pk, job.pk)


class PlatformCatalogueFilterTests(TestCase):
    def setUp(self):
        from apps.core.models import AppSetting

        self.user = get_user_model().objects.create_user(
            username="catalogue-user", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.create(
            name="Filter Platform", managed=True
        )
        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = ["usa", "europe"]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        self.platform.group_variants = True
        self.platform.group_game_versions = True
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )
        self.root = RootFolder.objects.create(
            path="/tmp/catalogue-filter", platform=self.platform
        )
        self.games = {}
        for title, region in (
            ("Filtered Game (Japan)", Game.Region.JAPAN),
            ("Filtered Game (USA)", Game.Region.USA),
            ("Filtered Game (Europe)", Game.Region.EUROPE),
            ("Filtered Game (USA) (Proto 1)", Game.Region.USA),
            ("Filtered Game (USA) (Proto 3)", Game.Region.USA),
        ):
            self.games[title] = Game.objects.create(
                title=title,
                platform=self.platform,
                region=region,
                status=(
                    Game.Status.OWNED
                    if title
                    in {
                        "Filtered Game (Japan)",
                        "Filtered Game (USA) (Proto 1)",
                    }
                    else Game.Status.MISSING
                ),
            )
        GameFile.objects.create(
            root=self.root,
            game=self.games["Filtered Game (Japan)"],
            relative_path="Filtered Game (Japan).sfc",
            file_name="Filtered Game (Japan).sfc",
        )
        GameFile.objects.create(
            root=self.root,
            game=self.games["Filtered Game (USA) (Proto 1)"],
            relative_path="Filtered Game (USA) (Proto 1).sfc",
            file_name="Filtered Game (USA) (Proto 1).sfc",
        )

    def test_catalogue_games_uses_the_same_filtered_list(self):
        from apps.games.regions import catalogue_games, filtered_game_ids

        allowed = filtered_game_ids(self.platform)

        self.assertIsNotNone(allowed)
        self.assertEqual(
            set(
                catalogue_games(self.platform).values_list("pk", flat=True)
            ),
            set(allowed),
        )

    def test_listing_hides_non_priority_and_duplicate_versions(self):
        response = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Filtered Game (USA) (Proto 1)")
        self.assertNotContains(response, "Filtered Game (Japan)")
        self.assertNotContains(response, "Filtered Game (Europe)")
        self.assertNotContains(response, "Filtered Game (USA) (Proto 3)")
        self.assertNotContains(response, ">Filtered Game (USA)<")
        self.assertEqual(response.context["counts"]["total"], 1)
        self.assertEqual(response.context["counts"]["owned"], 1)


class MultiPartDownloadActionTests(TestCase):
    def setUp(self):
        from apps.dats.models import DatFile, DatGame
        from apps.library.models import GameFile, RootFolder

        self.user = get_user_model().objects.create_user(
            username="multipart-user", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.create(
            name="Multi-part Actions", extensions=".bin,.zip"
        )
        dat = DatFile.objects.create(
            platform=self.platform, name="Multi Actions", is_primary=True
        )
        for disc in ("Disc 1", "Disc 2"):
            DatGame.objects.create(
                dat=dat,
                name=f"Action Game (USA) ({disc})",
                rom_name=f"Action Game (USA) ({disc}).bin",
                crc="AAAAAAAA" if disc == "Disc 1" else "BBBBBBBB",
                region="USA",
            )
        self.game = Game.objects.create(
            title="Action Game",
            platform=self.platform,
            region=Game.Region.USA,
            status=Game.Status.OWNED,
        )
        root = RootFolder.objects.create(
            path="/tmp/multi-part-action-tests", platform=self.platform
        )
        GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path="Action Game (USA) (Disc 1).bin",
            file_name="Action Game (USA) (Disc 1).bin",
            extension=".bin",
        )
        self.indexer = Indexer.objects.create(
            name="Direct multi indexer",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://example.com",
        )

    @patch("apps.games.views.queue_release_download", return_value=(None, "direct"))
    def test_release_download_allows_missing_disc_only(self, queue):
        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": self.indexer.pk,
                "url": "https://example.com/files/action-disc-2.zip",
                "title": "Action Game (USA) (Disc 2).zip",
            },
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        queue.assert_called_once()

        queue.reset_mock()
        response = self.client.post(
            reverse("games:release_download", args=[self.game.pk]),
            {
                "indexer_id": self.indexer.pk,
                "url": "https://example.com/files/action-disc-1.zip",
                "title": "Action Game (USA) (Disc 1).zip",
            },
        )
        self.assertRedirects(response, self.game.get_absolute_url())
        queue.assert_not_called()

    @patch("apps.games.views.start_indexer_search")
    def test_auto_search_allows_owned_incomplete_game(self, start):
        start.return_value = (None, True)

        response = self.client.post(
            reverse("games:auto_search", args=[self.game.pk])
        )

        self.assertRedirects(response, self.game.get_absolute_url())
        start.assert_called_once_with(self.game, self.user, auto=True)

    def test_detail_and_platform_listing_enable_actions_for_incomplete_part(self):
        detail = self.client.get(self.game.get_absolute_url())
        self.assertContains(
            detail,
            reverse("games:release_search_start", args=[self.game.pk]),
        )
        listing = self.client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(
            listing,
            reverse("games:auto_search", args=[self.game.pk]),
        )
        self.assertContains(
            listing,
            reverse("games:release_search_start", args=[self.game.pk]),
        )
