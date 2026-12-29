import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse

from apps.dats.models import DatFile
from apps.games.models import Game
from apps.platforms.models import Platform


class PlatformCatalogTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.client.force_login(self.user)

    def test_spanish_game_count_uses_the_plural_form(self):
        from django.utils import translation
        from django.utils.translation import ngettext

        with translation.override("es"):
            self.assertEqual(ngettext("game", "games", 1), "juego")
            self.assertEqual(ngettext("game", "games", 3051), "juegos")

    def test_romm_catalog_is_loaded_by_migrations(self):
        from apps.platforms.catalog import load_catalog

        self.assertGreaterEqual(Platform.objects.count(), 335)
        nes = Platform.objects.get(slug="nes")
        self.assertEqual(nes.name, "Nintendo Entertainment System")
        self.assertEqual(nes.folder_name, "nes")
        self.assertFalse(nes.managed)
        self.assertTrue(nes.icon)
        self.assertFalse(Platform.objects.filter(slug="android").exists())
        self.assertFalse(Platform.objects.filter(slug="playstation-now").exists())
        self.assertEqual(
            Platform.objects.exclude(extensions="").count(),
            Platform.objects.count(),
        )
        entries = load_catalog()
        self.assertTrue(all(entry.get("description") for entry in entries))
        self.assertTrue(all(entry.get("icon") for entry in entries))
        psp = Platform.objects.get(slug="psp")
        psvita = Platform.objects.get(slug="psvita")
        self.assertIn(".pbp", psp.extensions.split(","))
        self.assertIn(".pkg", psvita.extensions.split(","))
        self.assertEqual(
            Platform.objects.get(slug="sega-pico").extensions,
            ".md,.bin,.gen,.pco",
        )
        self.assertIn(".wad", Platform.objects.get(slug="wii").extensions.split(","))
        self.assertIn(".qd", Platform.objects.get(slug="fds").extensions.split(","))
        self.assertIn(
            ".pkg", Platform.objects.get(slug="psp-minis").extensions.split(",")
        )
        self.assertIn(
            ".lyx", Platform.objects.get(slug="lynx").extensions.split(",")
        )
        self.assertIn(
            ".scl", Platform.objects.get(slug="zxs").extensions.split(",")
        )
        self.assertNotIn(
            ".iso", Platform.objects.get(slug="sega-pico").extensions.split(",")
        )

    def test_custom_platform_creation_is_not_available(self):
        with self.assertRaises(NoReverseMatch):
            reverse("platforms:add")

    def test_catalog_enables_and_disables_platforms(self):
        platform = Platform.objects.get(slug="arcade")
        self.assertFalse(platform.managed)

        response = self.client.post(reverse("platforms:enable", args=[platform.pk]))
        self.assertRedirects(response, reverse("platforms:catalog"))
        platform.refresh_from_db()
        self.assertTrue(platform.managed)

        response = self.client.post(
            reverse("platforms:disable", args=[platform.pk]),
            {"next": reverse("platforms:list")},
        )
        self.assertRedirects(response, reverse("platforms:list"))
        platform.refresh_from_db()
        self.assertFalse(platform.managed)

    def test_add_platform_form_shows_all_options(self):
        platform = Platform.objects.get(slug="arcade")
        response = self.client.get(
            reverse("platforms:add_confirm", args=[platform.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Monitor all games")
        self.assertContains(response, "Use unowned games as search targets")
        self.assertContains(response, "Subfolder")
        self.assertContains(response, "ROM extensions")
        self.assertContains(response, "Group regional variants (1G1R)")
        self.assertContains(response, "Group game versions")
        self.assertContains(response, "Use global 1G1R regions")

    def test_add_platform_modal_returns_partial(self):
        platform = Platform.objects.get(slug="arcade")
        response = self.client.get(
            reverse("platforms:add_confirm", args=[platform.pk]) + "?modal=1"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-platform-form")
        self.assertNotContains(response, "<aside")

    def test_add_platform_form_saves_all_options(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="arcade")
        response = self.client.post(
            reverse("platforms:add_confirm", args=[platform.pk]),
            {
                "folder_name": "arcade",
                "extensions": ".zip,.7z",
                "import_format": "7z",
                "compression_level": "7",
                "bios_required": "on",
                "monitored": "on",
                "search_missing": "on",
                "group_variants": "on",
                "use_global_one_game_one_rom": "on",
                "regions_order": "usa,europe",
            },
        )
        self.assertRedirects(
            response, reverse("platforms:detail", args=[platform.pk])
        )
        platform.refresh_from_db()
        self.assertTrue(platform.managed)
        self.assertEqual(platform.import_format, "7z")
        self.assertEqual(platform.compression_level, 7)
        self.assertTrue(platform.group_variants)
        self.assertTrue(platform.search_missing)
        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.DAT_SYNC, platform=platform
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(job.data["platform_id"], platform.pk)

    def test_add_platform_ajax_returns_json(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="arcade")
        response = self.client.post(
            reverse("platforms:add_confirm", args=[platform.pk]),
            {
                "folder_name": "arcade",
                "extensions": ".zip",
                "import_format": "zip",
                "compression_level": "6",
                "monitored": "on",
                "group_variants": "on",
                "use_global_one_game_one_rom": "on",
                "regions_order": "usa,europe",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(
            response.content,
            {"ok": True, "close": True},
        )
        platform.refresh_from_db()
        self.assertTrue(platform.managed)
        self.assertTrue(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.DAT_SYNC,
                platform=platform,
                status=BackgroundJob.Status.QUEUED,
            ).exists()
        )

    @patch("apps.dats.sync.sync_platform_dat")
    def test_dat_sync_job_can_target_one_platform(self, sync_dat):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_dat_sync

        sync_dat.return_value = {"status": "updated", "entries": 3}
        first = Platform.objects.create(name="Single DAT target", managed=True)
        Platform.objects.create(name="Other DAT target", managed=True)
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DAT_SYNC,
            platform=first,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
            data={"platform_id": first.pk},
        )

        _run_dat_sync(job.pk)

        sync_dat.assert_called_once()
        self.assertEqual(sync_dat.call_args.args, (first,))
        self.assertIn("should_cancel", sync_dat.call_args.kwargs)
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.progress_current, 1)
        self.assertEqual(job.progress_total, 1)

    @patch("apps.dats.game_sync.reapply_one_game_one_rom")
    def test_catalogue_filter_job_updates_one_platform(self, reapply):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_catalogue_filter

        reapply.return_value = {"created": 1, "removed": 2, "platforms": 1}
        platform = Platform.objects.create(
            name="Catalogue filter target", managed=True
        )
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.CATALOGUE_FILTER,
            platform=platform,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
            data={"platform_id": platform.pk},
        )

        _run_catalogue_filter(job.pk)

        reapply.assert_called_once_with(platform)
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.progress_current, 1)
        self.assertEqual(job.progress_total, 1)
        self.assertEqual(job.data["counts"]["created"], 1)
        self.assertEqual(job.data["counts"]["removed"], 2)

    def test_edit_platform_modal_returns_partial(self):
        platform = Platform.objects.get(slug="arcade")
        platform.managed = True
        platform.save(update_fields=["managed"])
        response = self.client.get(
            reverse("platforms:edit", args=[platform.pk]) + "?modal=1"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-platform-form")
        self.assertNotContains(response, "<aside")

    def test_add_platform_applies_monitoring_and_search_choices(self):
        from apps.games.models import Game

        platform = Platform.objects.get(slug="arcade")
        missing = Game.objects.create(
            title="Pac-Man", platform=platform, status=Game.Status.MISSING
        )
        owned = Game.objects.create(
            title="Galaga", platform=platform, status=Game.Status.OWNED
        )

        response = self.client.post(
            reverse("platforms:enable", args=[platform.pk]),
            {"monitor_confirmed": "1", "search_missing": "on"},
        )
        self.assertRedirects(response, reverse("platforms:catalog"))

        platform.refresh_from_db()
        missing.refresh_from_db()
        owned.refresh_from_db()
        self.assertTrue(platform.managed)
        self.assertFalse(platform.monitored)
        self.assertTrue(platform.search_missing)
        self.assertFalse(missing.monitored)
        self.assertFalse(owned.monitored)
        # Nothing was monitored, so nothing is queued for search either.
        self.assertEqual(missing.status, Game.Status.MISSING)

    def test_add_platform_monitors_and_searches_every_game(self):
        from apps.games.models import Game

        platform = Platform.objects.get(slug="arcade")
        missing = Game.objects.create(
            title="Pac-Man", platform=platform, status=Game.Status.MISSING
        )
        owned = Game.objects.create(
            title="Galaga", platform=platform, status=Game.Status.OWNED
        )

        self.client.post(
            reverse("platforms:enable", args=[platform.pk]),
            {
                "monitor_confirmed": "1",
                "monitor_all": "on",
                "search_missing": "on",
            },
        )

        platform.refresh_from_db()
        missing.refresh_from_db()
        owned.refresh_from_db()
        self.assertTrue(platform.monitored)
        self.assertTrue(platform.search_missing)
        self.assertTrue(missing.monitored)
        self.assertTrue(owned.monitored)
        self.assertEqual(missing.status, Game.Status.MISSING)
        self.assertEqual(missing.display_status_label, "Monitored")
        self.assertEqual(owned.status, Game.Status.OWNED)

    def test_platform_list_only_shows_managed_platforms(self):
        managed = Platform.objects.get(slug="nes")
        managed.managed = True
        managed.save(update_fields=["managed"])

        response = self.client.get(reverse("platforms:list"))
        self.assertContains(response, "Nintendo Entertainment System")
        self.assertNotContains(response, "Atari 2600")

    def test_managed_platform_list_can_sort_by_name(self):
        first = Platform.objects.create(
            name="Zeta Managed",
            manufacturer="Alpha",
            sort_order=1,
            managed=True,
        )
        second = Platform.objects.create(
            name="Alpha Managed",
            manufacturer="Zeta",
            sort_order=2,
            managed=True,
        )

        default = self.client.get(reverse("platforms:list"))
        ordered = [
            platform
            for platform in default.context["object_list"]
            if platform.pk in {first.pk, second.pk}
        ]
        self.assertEqual([platform.pk for platform in ordered], [first.pk, second.pk])

        response = self.client.get(
            reverse("platforms:list"), {"sort": "name"}
        )
        ordered = [
            platform
            for platform in response.context["object_list"]
            if platform.pk in {first.pk, second.pk}
        ]
        self.assertEqual([platform.pk for platform in ordered], [second.pk, first.pk])

    def test_catalog_can_sort_by_name(self):
        first = Platform.objects.create(
            name="Zeta Sorting Test",
            manufacturer="Alpha",
            sort_order=1,
        )
        second = Platform.objects.create(
            name="Alpha Sorting Test",
            manufacturer="Zeta",
            sort_order=2,
        )

        response = self.client.get(
            reverse("platforms:catalog"),
            {"q": "Sorting Test", "sort": "name"},
        )
        ordered = [platform.pk for platform in response.context["object_list"]]
        self.assertEqual(ordered, [second.pk, first.pk])

        response = self.client.get(
            reverse("platforms:catalog"),
            {"q": "Sorting Test"},
        )
        ordered = [platform.pk for platform in response.context["object_list"]]
        self.assertEqual(ordered, [first.pk, second.pk])

    def test_catalog_search(self):
        response = self.client.get(reverse("platforms:catalog"), {"q": "atari"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Atari 2600")
        self.assertNotContains(response, "Nintendo Entertainment System")

    def test_catalog_sync_preserves_custom_subfolder(self):
        platform = Platform.objects.get(slug="snes")
        platform.folder_name = "mi-super-nintendo"
        platform.save(update_fields=["folder_name"])

        from apps.platforms.catalog import sync_catalog

        sync_catalog()
        platform.refresh_from_db()
        self.assertEqual(platform.folder_name, "mi-super-nintendo")

    def test_platform_dat_sync_button_queues_job(self):
        from apps.core.models import BackgroundJob

        Platform.objects.filter(slug="nes").update(managed=True)
        response = self.client.post(
            reverse("platforms:sync_dats"),
            {"next": reverse("platforms:list")},
        )
        self.assertRedirects(response, reverse("platforms:list"))
        job = BackgroundJob.objects.get(kind=BackgroundJob.Kind.DAT_SYNC)
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)

    @patch("apps.dats.sync.sync_platform_dat")
    def test_dat_sync_worker_updates_job_and_notifies(self, sync_platform):
        from apps.core.models import BackgroundJob, Notification
        from apps.core.tasks import _run_dat_sync

        platform = Platform.objects.get(slug="nes")
        platform.managed = True
        platform.save(update_fields=["managed"])
        sync_platform.return_value = {
            "platform": platform.name,
            "slug": platform.slug,
            "status": "updated",
            "entries": 10,
            "games_created": 3,
            "games_removed": 1,
            "error": None,
        }
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DAT_SYNC,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
        )

        _run_dat_sync(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertIn("1 updated", job.message)
        self.assertIn("3 new games added", job.message)
        self.assertIn("1 game removed", job.message)
        self.assertIn(
            f"Catalogue changes by platform: {platform.name}: "
            "3 added, 1 removed.",
            job.message,
        )
        self.assertEqual(job.progress_current, job.progress_total)
        self.assertEqual(
            job.data["platforms"][0]["games_created"], 3
        )
        self.assertTrue(
            Notification.objects.filter(
                user=self.user, title__contains="DAT update finished"
            ).exists()
        )

    @patch("apps.dats.sync.sync_platform_dat")
    def test_dat_sync_report_includes_platform_errors(self, sync_platform):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_dat_sync

        platform = Platform.objects.get(slug="nes")
        platform.managed = True
        platform.save(update_fields=["managed"])
        sync_platform.return_value = {
            "platform": platform.name,
            "slug": platform.slug,
            "status": "error",
            "entries": 0,
            "games_created": 0,
            "games_removed": 0,
            "error": "upstream unavailable",
        }
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DAT_SYNC,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
        )

        _run_dat_sync(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.ERROR)
        self.assertIn(
            f"Errors by platform: {platform.name}: upstream unavailable.",
            job.message,
        )

    @patch("apps.dats.sync.sync_platform_dat")
    def test_dat_sync_errors_are_written_to_server_log(self, sync_platform):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_dat_sync

        platform = Platform.objects.get(slug="dos")
        platform.managed = True
        platform.save(update_fields=["managed"])
        sync_platform.return_value = {
            "platform": platform.name,
            "slug": platform.slug,
            "status": "error",
            "entries": 0,
            "games_created": 0,
            "games_removed": 0,
            "error": "Invalid DAT: not well-formed (invalid token)",
        }
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DAT_SYNC,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
        )

        with self.assertLogs("apps.core.tasks", level="ERROR") as captured:
            _run_dat_sync(job.pk)

        output = "\n".join(captured.output)
        self.assertIn("DAT sync DOS failed", output)
        self.assertIn("Invalid DAT: not well-formed", output)
        self.assertIn("Errors by platform: DOS", output)

    def test_platform_list_has_reset_catalogue_modal(self):
        response = self.client.get(reverse("platforms:list"))

        self.assertContains(response, "data-reset-open")
        self.assertContains(response, "data-reset-modal")
        self.assertContains(
            response,
            f'action="{reverse("platforms:reset_catalogue")}"',
        )

    def test_platform_list_actions_use_icon_buttons_and_action_menu(self):
        response = self.client.get(reverse("platforms:list"))

        self.assertContains(response, 'data-tooltip="Refresh DAT catalogues for managed platforms"')
        self.assertContains(response, 'data-tooltip="Platform catalog"')
        self.assertContains(response, "data-action-menu")
        self.assertContains(response, 'data-tooltip="More actions"')
        self.assertContains(response, reverse("platforms:sync_romm"))
        self.assertContains(response, reverse("platforms:dat_coverage"))
        self.assertContains(response, "btn-icon-with-count")

    def test_catalog_uses_platform_card_layout_and_toolbar_summary(self):
        response = self.client.get(reverse("platforms:catalog"))

        self.assertContains(response, 'class="platform-grid"')
        self.assertContains(response, 'class="platform-card')
        self.assertContains(response, 'class="platform-banner"')
        self.assertContains(response, 'class="platform-card-actions"')
        self.assertNotContains(response, 'class="catalog-card')
        self.assertContains(response, 'class="result-count"')
        self.assertContains(response, "supported by RomM")
        self.assertContains(
            response, 'data-tooltip="Managed platforms"'
        )

    def test_reset_catalogue_queues_job(self):
        from apps.core.models import BackgroundJob

        response = self.client.post(
            reverse("platforms:reset_catalogue"),
            {"next": reverse("platforms:list")},
        )
        self.assertRedirects(response, reverse("platforms:list"))
        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.CATALOGUE_RESET
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)

    @patch("apps.library.services.scan_platform")
    @patch("apps.dats.sync.sync_platform_dat")
    def test_catalogue_reset_worker_rebuilds_and_scans(
        self, sync_dat, scan_platform
    ):
        from apps.core.models import BackgroundJob, Notification
        from apps.core.tasks import (
            _run_catalogue_reset,
            _run_dat_sync,
            _run_library_scan,
        )
        from apps.games.models import Game

        platform = Platform.objects.get(slug="nes")
        platform.managed = True
        platform.save(update_fields=["managed"])
        Game.objects.create(title="Old Game", platform=platform)
        sync_dat.return_value = {
            "status": "updated",
            "entries": 10,
            "error": None,
        }
        scan_platform.return_value = {
            "roots": 1,
            "files_found": 0,
            "files_imported": 0,
            "files_removed": 0,
            "failed": 0,
        }
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.CATALOGUE_RESET,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
        )

        _run_catalogue_reset(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.WAITING)
        self.assertEqual(Game.objects.filter(platform=platform).count(), 0)
        sync_dat.assert_not_called()
        scan_platform.assert_not_called()
        dat_job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.DAT_SYNC
        )
        self.assertEqual(dat_job.status, BackgroundJob.Status.QUEUED)
        self.assertTrue(dat_job.data["force"])
        self.assertEqual(
            dat_job.data["catalogue_reset_job_id"], job.pk
        )
        self.assertIn(platform.pk, dat_job.data["platform_ids"])

        _run_dat_sync(dat_job.pk)

        dat_job.refresh_from_db()
        self.assertEqual(dat_job.status, BackgroundJob.Status.SUCCESS)
        sync_dat.assert_called_once()
        self.assertEqual(sync_dat.call_args.args, (platform,))
        self.assertTrue(sync_dat.call_args.kwargs["force"])
        self.assertIn("should_cancel", sync_dat.call_args.kwargs)
        scan_platform.assert_not_called()
        scan_job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.SCAN, platform=platform
        )
        self.assertEqual(scan_job.status, BackgroundJob.Status.QUEUED)
        self.assertTrue(scan_job.data["full"])
        self.assertEqual(
            scan_job.data["catalogue_reset_job_id"], job.pk
        )
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.WAITING)
        self.assertEqual(job.data["phase"], "scanning")

        _run_library_scan(scan_job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.progress_current, 1)
        self.assertEqual(job.progress_total, 1)
        self.assertEqual(Game.objects.filter(platform=platform).count(), 0)
        scan_platform.assert_called_once()
        self.assertTrue(
            Notification.objects.filter(
                user=self.user, title__contains="Catalogue reset finished"
            ).exists()
        )

    def test_platform_reset_catalogue_queues_job_for_one_platform(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="arcade")
        platform.managed = True
        platform.save(update_fields=["managed"])

        response = self.client.post(
            reverse(
                "platforms:reset_catalogue_platform", args=[platform.pk]
            ),
            {"next": reverse("platforms:detail", args=[platform.pk])},
            follow=True,
        )
        self.assertRedirects(
            response, reverse("platforms:detail", args=[platform.pk])
        )
        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.CATALOGUE_RESET
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(job.data["platform_id"], platform.pk)
        self.assertContains(
            response, "Rebuilding the Arcade catalogue in the background"
        )

    def test_platform_reset_catalogue_endpoint_rejects_unmanaged(self):
        platform = Platform.objects.get(slug="nes")
        platform.managed = False
        platform.save(update_fields=["managed"])
        response = self.client.post(
            reverse(
                "platforms:reset_catalogue_platform", args=[platform.pk]
            )
        )
        self.assertEqual(response.status_code, 404)

    @patch("apps.library.services.scan_platform")
    @patch("apps.dats.sync.sync_platform_dat")
    def test_single_platform_catalogue_reset_only_rebuilds_target(
        self, sync_dat, scan_platform
    ):
        from apps.core.models import BackgroundJob, Notification
        from apps.core.tasks import (
            _run_catalogue_reset,
            _run_dat_sync,
            _run_library_scan,
        )
        from apps.games.models import Game

        target = Platform.objects.get(slug="nes")
        target.managed = True
        target.save(update_fields=["managed"])
        other = Platform.objects.get(slug="arcade")
        other.managed = True
        other.save(update_fields=["managed"])
        Game.objects.create(title="NES Old Game", platform=target)
        Game.objects.create(title="Arcade Old Game", platform=other)
        sync_dat.return_value = {
            "status": "updated",
            "entries": 10,
            "error": None,
        }
        scan_platform.return_value = {
            "roots": 1,
            "files_found": 0,
            "files_imported": 0,
            "files_removed": 0,
            "failed": 0,
        }
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.CATALOGUE_RESET,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
            data={"platform_id": target.pk},
        )

        _run_catalogue_reset(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.WAITING)
        self.assertFalse(Game.objects.filter(platform=target).exists())
        self.assertTrue(
            Game.objects.filter(
                platform=other, title="Arcade Old Game"
            ).exists()
        )
        dat_job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.DAT_SYNC
        )
        self.assertEqual(dat_job.platform_id, target.pk)
        self.assertEqual(dat_job.data["platform_ids"], [target.pk])
        sync_dat.assert_not_called()

        _run_dat_sync(dat_job.pk)

        sync_dat.assert_called_once()
        self.assertEqual(sync_dat.call_args.args, (target,))
        self.assertTrue(sync_dat.call_args.kwargs["force"])
        self.assertIn("should_cancel", sync_dat.call_args.kwargs)
        scan_job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.SCAN, platform=target
        )
        self.assertEqual(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.SCAN
            ).count(),
            1,
        )

        _run_library_scan(scan_job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        scan_platform.assert_called_once()
        self.assertEqual(scan_platform.call_args.args[0].pk, target.pk)
        self.assertEqual(job.data["platform_id"], target.pk)
        notification = Notification.objects.get(
            user=self.user, title__contains="Catalogue reset finished"
        )
        self.assertEqual(
            notification.url,
            reverse("platforms:detail", args=[target.pk]),
        )
        self.assertIn("Nintendo Entertainment System", job.message)

    @patch("apps.library.services.scan_platform")
    @patch("apps.dats.sync.sync_platform_dat")
    def test_catalogue_reset_queues_independent_scans_and_waits_for_all(
        self, sync_dat, scan_platform
    ):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import (
            _run_catalogue_reset,
            _run_dat_sync,
            _run_library_scan,
        )

        Platform.objects.update(managed=False)
        first = Platform.objects.create(
            name="Reset Scan A", slug="reset-scan-a", managed=True
        )
        second = Platform.objects.create(
            name="Reset Scan B", slug="reset-scan-b", managed=True
        )
        sync_dat.return_value = {"status": "updated", "entries": 1}
        scan_platform.return_value = {
            "roots": 1,
            "files_found": 0,
            "files_imported": 0,
            "files_removed": 0,
            "failed": 0,
        }
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.CATALOGUE_RESET,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
        )

        _run_catalogue_reset(job.pk)
        dat_job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.DAT_SYNC
        )
        _run_dat_sync(dat_job.pk)

        scans = list(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.SCAN
            ).order_by("pk")
        )
        self.assertEqual(
            {scan.platform_id for scan in scans}, {first.pk, second.pk}
        )
        self.assertTrue(all(scan.data.get("full") for scan in scans))
        self.assertTrue(
            all(
                scan.data.get("catalogue_reset_job_id") == job.pk
                for scan in scans
            )
        )

        _run_library_scan(scans[0].pk)
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.WAITING)
        self.assertEqual(job.progress_current, 1)
        self.assertEqual(job.progress_total, 2)

        _run_library_scan(scans[1].pk)
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.progress_current, 2)
        self.assertEqual(job.progress_total, 2)
        self.assertEqual(scan_platform.call_count, 2)

    def test_catalogue_reset_rejects_overlapping_dat_update(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_catalogue_reset
        from apps.games.models import Game

        Platform.objects.update(managed=False)
        platform = Platform.objects.create(
            name="Reset Conflict", slug="reset-conflict", managed=True
        )
        Game.objects.create(title="Keep Me", platform=platform)
        BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DAT_SYNC,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            data={},
        )
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.CATALOGUE_RESET,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
            data={"platform_id": platform.pk},
        )

        _run_catalogue_reset(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.ERROR)
        self.assertIn("DAT update is already running", job.message)
        self.assertTrue(
            Game.objects.filter(
                platform=platform, title="Keep Me"
            ).exists()
        )

    def test_platform_detail_actions_breadcrumb_and_reset_modal(self):
        platform = Platform.objects.get(slug="nes")
        platform.managed = True
        platform.save(update_fields=["managed"])
        response = self.client.get(
            reverse("platforms:detail", args=[platform.pk])
        )
        self.assertContains(response, 'class="back-link"')
        self.assertContains(response, "All platforms")
        self.assertNotContains(response, "Back to platforms")
        self.assertContains(response, 'data-tooltip="Browse games"')
        self.assertContains(response, 'data-tooltip="Edit"')
        self.assertContains(response, "data-action-menu")
        self.assertContains(response, "data-reset-modal")
        self.assertContains(
            response,
            f'action="{reverse("platforms:reset_catalogue_platform", args=[platform.pk])}"',
        )
        self.assertContains(response, "Other platforms are not affected.")

    def test_platform_dat_sync_requires_post(self):
        response = self.client.get(reverse("platforms:sync_dats"))
        self.assertEqual(response.status_code, 405)

    def test_disc_import_settings_are_saved(self):
        platform = Platform.objects.get(slug="psx")
        platform.managed = True
        platform.save(update_fields=["managed"])

        self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "psx",
                "extensions": ".cue,.bin,.iso",
                "import_format": "zip",
                "compression_level": "5",
                "disc_import_format": "chd",
                "disc_compression_level": "3",
                "chd_codecs_order": "lzma,zlib",
                "monitored": "on",
                "regions_order": "usa",
            },
        )

        platform.refresh_from_db()
        self.assertEqual(platform.disc_import_format, "chd")
        self.assertEqual(platform.disc_compression_level, 3)
        self.assertEqual(platform.chd_codecs, ["lzma", "zlib"])

    def test_duplicate_chd_codecs_are_rejected(self):
        from apps.platforms.forms import PlatformForm

        platform = Platform.objects.get(slug="psx")
        form = PlatformForm(
            data={
                "folder_name": "psx",
                "extensions": ".cue,.iso",
                "import_format": "zip",
                "compression_level": "6",
                "disc_import_format": "chd",
                "chd_codecs_order": "lzma,lzma",
                "regions_order": "usa",
            },
            instance=platform,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("disc_import_format", form.errors)

    def test_disc_platform_form_renders_the_codec_builder(self):
        platform = Platform.objects.get(slug="psx")
        platform.managed = True
        platform.disc_import_format = "chd"
        platform.chd_codecs = ["lzma", "zlib"]
        platform.save(
            update_fields=["managed", "disc_import_format", "chd_codecs"]
        )

        response = self.client.get(
            reverse("platforms:edit", args=[platform.pk])
        )

        self.assertContains(response, "data-chd-codecs")
        self.assertContains(response, 'value="lzma,zlib"')
        self.assertContains(response, "Add codec")
        self.assertContains(response, "data-rom-compression")
        self.assertContains(response, "data-disc-compression")
        # BIOS must always start a new row, even when the disc compression
        # control is hidden ("Same as ROM format").
        self.assertContains(response, "field field-check field-bios")

        html = response.content.decode()
        disc_position = html.index('id="id_disc_import_format"')
        disc_level_position = html.index("data-disc-compression")
        codec_position = html.index("data-chd-codecs-section")
        self.assertLess(disc_position, disc_level_position)
        self.assertLess(disc_level_position, codec_position)

    def test_cartridge_platform_form_hides_disc_settings(self):
        platform = Platform.objects.get(slug="snes")
        platform.managed = True
        platform.save(update_fields=["managed"])

        response = self.client.get(
            reverse("platforms:edit", args=[platform.pk])
        )

        self.assertNotContains(response, "Disc image format")
        self.assertNotContains(response, "CHD compression")

    def test_platform_edit_queues_catalogue_filter_job(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="snes")
        platform.managed = True
        platform.save(update_fields=["managed"])

        self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "snes",
                "extensions": ".sfc,.smc",
                "monitored": "on",
                "regions_order": "usa,europe",
            },
        )

        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.CATALOGUE_FILTER,
            platform=platform,
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(job.data["platform_id"], platform.pk)

    def test_dos_source_field_is_only_rendered_for_dos(self):
        dos = Platform.objects.get(slug="dos")
        dos.managed = True
        dos.save(update_fields=["managed"])
        snes = Platform.objects.get(slug="snes")
        snes.managed = True
        snes.save(update_fields=["managed"])

        dos_response = self.client.get(
            reverse("platforms:edit", args=[dos.pk])
        )
        self.assertContains(dos_response, "DOS DAT source")
        self.assertContains(dos_response, 'name="dos_dat_source"')
        self.assertContains(dos_response, "Total DOS Collection (TDC)")
        self.assertContains(dos_response, "PureDOS")
        self.assertContains(dos_response, "Libretro")
        self.assertContains(dos_response, "Filter non-game TDC entries")
        self.assertContains(dos_response, 'name="dos_tdc_filter_noise"')
        self.assertContains(dos_response, "game counts can change abruptly")

        other_response = self.client.get(
            reverse("platforms:edit", args=[snes.pk])
        )
        self.assertNotContains(other_response, 'name="dos_dat_source"')
        self.assertNotContains(other_response, "DOS DAT source")
        self.assertNotContains(other_response, 'name="dos_tdc_filter_noise"')
        self.assertNotContains(other_response, "Filter non-game TDC entries")

    def test_editing_dos_source_queues_catalogue_reset(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="dos")
        platform.managed = True
        platform.save(update_fields=["managed"])

        response = self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "dos",
                "extensions": ".zip,.7z",
                "import_format": "zip",
                "compression_level": "6",
                "monitored": "on",
                "group_variants": "on",
                "dos_dat_source": "puredos",
                "dos_tdc_filter_noise": "on",
                "regions_order": "usa,europe",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        platform.refresh_from_db()
        self.assertEqual(platform.dos_dat_source, "puredos")
        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.CATALOGUE_RESET
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(job.data["platform_id"], platform.pk)
        self.assertFalse(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.CATALOGUE_FILTER,
                platform=platform,
            ).exists()
        )
        self.assertContains(response, "game counts can change abruptly")
        self.assertContains(response, "PureDOS")

    def test_saving_dos_without_source_change_only_reapplies_filters(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="dos")
        platform.managed = True
        platform.save(update_fields=["managed"])

        self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "dos",
                "extensions": ".zip,.7z",
                "import_format": "zip",
                "compression_level": "6",
                "monitored": "on",
                "group_variants": "on",
                "dos_dat_source": "tdc",
                "dos_tdc_filter_noise": "on",
                "regions_order": "usa,europe",
            },
        )

        platform.refresh_from_db()
        self.assertEqual(platform.dos_dat_source, "tdc")
        self.assertTrue(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.CATALOGUE_FILTER,
                platform=platform,
            ).exists()
        )
        self.assertFalse(
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.CATALOGUE_RESET
            ).exists()
        )

    def test_dos_detail_shows_selected_source_and_rebuild_warning(self):
        platform = Platform.objects.get(slug="dos")
        platform.managed = True
        platform.save(update_fields=["managed"])

        response = self.client.get(
            reverse("platforms:detail", args=[platform.pk])
        )

        self.assertContains(response, "DOS DAT source")
        self.assertContains(response, "Total DOS Collection (TDC)")
        self.assertContains(response, "Filter non-game TDC entries")
        self.assertContains(response, "game counts can change abruptly")

    def test_toggling_tdc_filter_queues_catalogue_reset(self):
        from apps.core.models import BackgroundJob

        platform = Platform.objects.get(slug="dos")
        platform.managed = True
        platform.save(update_fields=["managed"])
        self.assertTrue(platform.dos_tdc_filter_noise)

        response = self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "dos",
                "extensions": ".zip,.7z",
                "import_format": "zip",
                "compression_level": "6",
                "monitored": "on",
                "group_variants": "on",
                "dos_dat_source": "tdc",
                "regions_order": "usa,europe",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        platform.refresh_from_db()
        self.assertFalse(platform.dos_tdc_filter_noise)
        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.CATALOGUE_RESET
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(job.data["platform_id"], platform.pk)
        self.assertContains(response, "TDC non-game filter disabled")
        self.assertContains(response, "game counts can change abruptly")

    def test_platform_region_override_is_saved(self):
        platform = Platform.objects.get(slug="snes")
        platform.managed = True
        platform.save(update_fields=["managed"])

        response = self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "snes",
                "extensions": ".sfc,.smc",
                "monitored": "on",
                "regions_order": "usa,europe,spain",
            },
        )

        self.assertEqual(response.status_code, 302)
        platform.refresh_from_db()
        self.assertFalse(platform.use_global_one_game_one_rom)
        self.assertEqual(
            platform.one_game_one_rom_regions, ["usa", "europe", "spain"]
        )


class PlatformDatImportTests(TestCase):
    DAT_TEXT = """clrmamepro (
    name "Test Arcade"
    version "1.0"
)

game (
    name "Pac-Man (World)"
    rom ( name "pacman.zip" size 123 crc AABBCCDD )
)
"""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="importer", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])
        self.tmp = tempfile.TemporaryDirectory()
        self.override = override_settings(DATA_DIR=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(self.tmp.cleanup)

    def test_import_dat_from_platform_page(self):
        response = self.client.post(
            reverse("platforms:import_dat", args=[self.platform.pk]),
            {
                "dat_file": SimpleUploadedFile(
                    "arcade.dat", self.DAT_TEXT.encode()
                )
            },
        )

        self.assertRedirects(
            response, reverse("platforms:detail", args=[self.platform.pk])
        )
        dat_file = DatFile.objects.get(platform=self.platform)
        self.assertEqual(dat_file.source, DatFile.Source.MANUAL)
        self.assertEqual(dat_file.entry_count, 1)
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform, title="Pac-Man"
            ).exists()
        )

    def test_import_rejects_non_dat_files(self):
        response = self.client.post(
            reverse("platforms:import_dat", args=[self.platform.pk]),
            {
                "dat_file": SimpleUploadedFile(
                    "arcade.zip", b"not a dat"
                )
            },
        )

        self.assertRedirects(
            response, reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertFalse(DatFile.objects.filter(platform=self.platform).exists())

    def test_import_rejects_binary_dat_content(self):
        response = self.client.post(
            reverse("platforms:import_dat", args=[self.platform.pk]),
            {
                "dat_file": SimpleUploadedFile(
                    "arcade.dat", self.DAT_TEXT.encode() + b"\x00"
                )
            },
        )

        self.assertRedirects(
            response, reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertFalse(DatFile.objects.filter(platform=self.platform).exists())

    def test_import_rejects_oversized_clone_list(self):
        from apps.platforms.forms import DatImportForm

        with patch.object(DatImportForm, "MAX_CLONE_LIST_BYTES", 10):
            response = self.client.post(
                reverse("platforms:import_dat", args=[self.platform.pk]),
                {
                    "dat_file": SimpleUploadedFile(
                        "arcade.dat", self.DAT_TEXT.encode()
                    ),
                    "clone_list": SimpleUploadedFile(
                        "clones.json", b'{"a": "' + b"x" * 20 + b'"}'
                    ),
                },
            )

        self.assertRedirects(
            response, reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertFalse(DatFile.objects.filter(platform=self.platform).exists())

    def test_platform_page_shows_import_form(self):
        response = self.client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )

        self.assertContains(response, "Import DAT")
        self.assertContains(response, 'name="dat_file"')
        self.assertNotContains(response, "no automatic DAT source")

    def test_platform_without_automatic_source_shows_hint(self):
        pcw = Platform.objects.get(slug="amstrad-pcw")
        pcw.managed = True
        pcw.save(update_fields=["managed"])

        response = self.client.get(
            reverse("platforms:detail", args=[pcw.pk])
        )

        self.assertContains(response, "no automatic DAT source")


class PlatformMameUiTests(TestCase):
    MAME_XML = """<?xml version="1.0"?>
<datafile>
  <header><name>MAME</name><description>MAME 0.290</description><version>0.290</version></header>
  <machine name="pacman" sourcefile="pacman/pacman.cpp" runnable="yes">
    <description>Pac-Man (Midway)</description>
    <year>1980</year>
    <manufacturer>Namco</manufacturer>
    <rom name="pacman.6e" size="4096" crc="c1e6ab10" region="maincpu"/>
  </machine>
</datafile>
"""
    PAGE_HTML = """
    <table>
      <tr><td><strong>0.28<span>9</span></strong></td><td>31/07 /20 26</td>
        <td><a href="https://www.progettosnaps.net/download/?tipo=dat_mame&amp;file=/dats/MAME/packs/MAME_Dats_289.7z">Download</a></td></tr>
      <tr><td><strong>0.288</strong></td><td>29/05/2026</td>
        <td><a href="https://www.progettosnaps.net/download/?tipo=dat_mame&amp;file=/dats/MAME/packs/MAME_Dats_288.7z">Download</a></td></tr>
    </table>
    """

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="mame-tester", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.288"
        self.platform.set_layout = "non-merged"
        self.platform.mame_dat_source = "progetto-snaps"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "set_layout",
                "mame_dat_source",
            ]
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.override = override_settings(DATA_DIR=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(self.tmp.cleanup)

    def _preview_data(self):
        return {
            "platform": self.platform,
            "version": "0.290",
            "layout": "split",
            "current_version": "0.288",
            "current_layout": "non-merged",
            "current_entries": 10,
            "target_entries": 12,
            "current_machines": 1,
            "target_machines": 2,
            "added_machines": ["galaga"],
            "removed_machines": [],
            "added_count": 1,
            "removed_count": 0,
            "unchanged_count": 1,
            "library_files": 7,
            "catalogue_games": 1,
            "source_url": "https://www.progettosnaps.net/MAME_Dats_290.7z",
            "date": "31/08/2026",
            "dat_checksum": "abc123",
            "cache_path": "/tmp/MAME 0.290.dat",
            "version_changed": True,
            "layout_changed": True,
        }

    @patch("apps.dats.mame_source._fetch_versions_html")
    def test_detail_shows_mame_selector_and_new_version_notice(self, fetch):
        from apps.dats.mame_source import refresh_mame_versions

        fetch.return_value = self.PAGE_HTML
        refresh_mame_versions()
        response = self.client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "MAME catalogue")
        self.assertContains(response, "Check available versions")
        self.assertContains(response, "New version available")
        self.assertContains(response, "MAME 0.289")
        self.assertContains(response, "Preview update")
        self.assertContains(response, 'name="version"')
        self.assertContains(response, 'name="set_layout"')
        self.assertContains(response, "pinned to 0.288")

    @patch("apps.platforms.views.read_mame_cache_meta")
    def test_detail_accepts_new_cache_meta_schema_without_source_url(self, meta):
        meta.return_value = {
            "version": "0.288",
            "package_url": "https://example.com/MAME_Dats_288.7z",
            "downloaded_at": "2026-12-19T14:32:03+00:00",
            "dat_sha256": "abc123",
        }
        response = self.client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "https://example.com/MAME_Dats_288.7z")
        self.assertContains(response, "2026-12-19T14:32:03+00:00")

    def test_platform_list_and_detail_show_romset_badge_for_arcade_only(self):
        nes = Platform.objects.get(slug="nes")
        nes.managed = True
        nes.mame_version = "0.288"
        nes.save(update_fields=["managed", "mame_version"])

        listing = self.client.get(reverse("platforms:list"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "romset-badge-static")
        self.assertNotContains(listing, "data-romset-layout-open")
        self.assertNotContains(listing, "data-romset-modal")
        self.assertEqual(
            listing.content.decode().count("Set: non-merged · MAME 0.288"), 1
        )

        detail = self.client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertContains(detail, "data-romset-layout-open")
        self.assertContains(detail, "Set: non-merged · MAME 0.288")
        self.assertContains(detail, "data-romset-modal")
        self.assertContains(detail, 'name="set_layout"')

        other = self.client.get(reverse("platforms:detail", args=[nes.pk]))
        self.assertNotContains(other, "data-romset-layout-open")
        self.assertNotContains(other, "data-romset-modal")

    def test_romset_badge_changes_layout_without_touching_version_or_files(self):
        response = self.client.post(
            reverse("platforms:mame_layout", args=[self.platform.pk]),
            {"set_layout": "merged", "next": reverse("platforms:list")},
            follow=True,
        )
        self.assertRedirects(response, reverse("platforms:list"))
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.set_layout, "merged")
        self.assertEqual(self.platform.mame_version, "0.288")
        self.assertContains(response, "Set: merged · MAME 0.288")
        self.assertContains(
            response,
            "Set layout for Arcade changed from non-merged to merged. "
            "Library ROM files were not modified.",
        )

    def test_romset_badge_rejects_invalid_layout_and_keeps_current_one(self):
        response = self.client.post(
            reverse("platforms:mame_layout", args=[self.platform.pk]),
            {"set_layout": "folder", "next": reverse("platforms:list")},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.set_layout, "non-merged")
        self.assertContains(response, "Unknown MAME set layout")

    def test_romset_badge_same_layout_reports_no_change(self):
        response = self.client.post(
            reverse("platforms:mame_layout", args=[self.platform.pk]),
            {"set_layout": "non-merged"},
            follow=True,
        )
        self.assertRedirects(
            response,
            reverse("platforms:detail", args=[self.platform.pk])
            + "#mame-catalogue",
        )
        self.assertContains(response, "Set layout is already non-merged.")

    def test_romset_badge_endpoint_rejects_non_arcade_platforms(self):
        nes = Platform.objects.get(slug="nes")
        response = self.client.post(
            reverse("platforms:mame_layout", args=[nes.pk]),
            {"set_layout": "merged"},
        )
        self.assertEqual(response.status_code, 404)

    def test_edit_saves_mame_layout_source_and_custom_url(self):
        response = self.client.post(
            reverse("platforms:edit", args=[self.platform.pk]),
            {
                "folder_name": "arcade",
                "extensions": ".zip,.7z,.chd",
                "import_format": "zip",
                "compression_level": "6",
                "set_layout": "merged",
                "mame_dat_source": "url",
                "mame_dat_url": "https://example.com/MAME.xml",
                "mame_chd_deep_verify": "on",
                "monitored": "on",
                "regions_order": "usa",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.set_layout, "merged")
        self.assertEqual(self.platform.mame_dat_source, "url")
        self.assertEqual(self.platform.mame_dat_url, "https://example.com/MAME.xml")
        self.assertTrue(self.platform.mame_chd_deep_verify)
        self.assertEqual(self.platform.mame_version, "0.288")

    def test_edit_custom_url_source_requires_a_url(self):
        response = self.client.post(
            reverse("platforms:edit", args=[self.platform.pk]),
            {
                "folder_name": "arcade",
                "extensions": ".zip,.7z,.chd",
                "import_format": "zip",
                "compression_level": "6",
                "set_layout": "non-merged",
                "mame_dat_source": "url",
                "mame_dat_url": "",
                "monitored": "on",
                "regions_order": "usa",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_dat_source, "progetto-snaps")

    def test_refresh_mame_versions_button(self):
        from apps.dats.mame_source import MameVersionInfo

        with patch(
            "apps.platforms.views.refresh_mame_versions",
            return_value=(MameVersionInfo("0.289", "31/07/2026"),),
        ):
            response = self.client.post(
                reverse("platforms:mame_versions", args=[self.platform.pk]),
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertRedirects(
            response,
            reverse("platforms:detail", args=[self.platform.pk])
            + "#mame-catalogue",
        )
        self.assertContains(response, "MAME versions refreshed")
        self.assertContains(response, "latest 0.289")

    @patch("apps.dats.sync.apply_mame_version")
    @patch("apps.dats.sync.preview_mame_update")
    def test_preview_and_confirm_flow_runs_in_background(self, preview, apply):
        from apps.core.models import BackgroundJob, Notification
        from apps.core.tasks import _run_mame_update

        preview.return_value = self._preview_data()
        url = reverse("platforms:mame_preview", args=[self.platform.pk])
        response = self.client.get(
            url, {"version": "0.290", "set_layout": "split"}
        )
        preview_job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.MAME_UPDATE
        )
        self.assertFalse(preview_job.data["apply"])
        self.assertRedirects(
            response,
            reverse(
                "platforms:mame_preview_job",
                args=[self.platform.pk, preview_job.pk],
            ),
        )
        status_url = reverse(
            "platforms:mame_preview_job",
            args=[self.platform.pk, preview_job.pk],
        )
        pending = self.client.get(status_url)
        self.assertEqual(pending.status_code, 200)
        self.assertContains(pending, "Preparing MAME update preview")
        preview.assert_not_called()

        _run_mame_update(preview_job.pk)
        preview_job.refresh_from_db()
        self.assertEqual(preview_job.status, BackgroundJob.Status.SUCCESS)
        preview.assert_called_once()
        result = self.client.get(status_url)
        self.assertEqual(result.status_code, 200)
        self.assertContains(result, "Preview MAME update")
        self.assertContains(result, "galaga")
        self.assertContains(result, "Library files preserved")
        self.assertContains(result, "Confirm and apply")
        self.assertContains(result, "Library ROM files are not modified")
        self.assertTrue(
            Notification.objects.filter(
                user=self.user,
                title="MAME update preview ready",
            ).exists()
        )

        apply.return_value = {
            "entries": 12,
            "version": "0.290",
            "layout": "split",
        }
        response = self.client.post(
            url,
            {"version": "0.290", "set_layout": "split", "confirm": "1"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "MAME update queued")
        apply_job = BackgroundJob.objects.exclude(pk=preview_job.pk).get(
            kind=BackgroundJob.Kind.MAME_UPDATE
        )
        self.assertTrue(apply_job.data["apply"])
        apply.assert_not_called()

        _run_mame_update(apply_job.pk)
        apply_job.refresh_from_db()
        self.assertEqual(apply_job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(apply.call_count, 1)
        args = apply.call_args.args
        self.assertEqual(args[0].pk, self.platform.pk)
        self.assertEqual(args[1:], ("0.290", "split"))
        self.assertIn(
            "Arcade is now pinned to MAME 0.290", apply_job.message
        )
        self.assertIn("Existing library files were not modified", apply_job.message)
        self.assertTrue(
            Notification.objects.filter(
                user=self.user,
                title="MAME update finished",
            ).exists()
        )

    def test_preview_rejects_invalid_layout(self):
        response = self.client.get(
            reverse("platforms:mame_preview", args=[self.platform.pk]),
            {"version": "0.289", "set_layout": "folder"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "folder")

    @patch("apps.platforms.views.import_dat_from_url")
    def test_import_from_custom_url(self, import_url):
        import_url.return_value = {"entries": 5, "name": "MAME"}
        response = self.client.post(
            reverse("platforms:import_dat_url", args=[self.platform.pk]),
            {"dat_url": "https://example.com/MAME.xml"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            import_url.call_args.args[0].pk, self.platform.pk
        )
        self.assertEqual(
            import_url.call_args.args[1], "https://example.com/MAME.xml"
        )
        self.assertContains(response, "Imported 5 entries from MAME")

    @patch("apps.platforms.views.import_dat_from_url")
    def test_import_from_url_rejects_invalid_url(self, import_url):
        response = self.client.post(
            reverse("platforms:import_dat_url", args=[self.platform.pk]),
            {"dat_url": "ftp://example.com/MAME.xml"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        import_url.assert_not_called()
        self.assertContains(response, "Only http:// and https:// URLs are allowed.")

    def test_manual_mame_xml_upload_pins_version_and_manual_source(self):
        response = self.client.post(
            reverse("platforms:import_dat", args=[self.platform.pk]),
            {
                "dat_file": SimpleUploadedFile(
                    "mame.xml", self.MAME_XML.encode()
                )
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_version, "0.290")
        self.assertEqual(self.platform.mame_dat_source, "manual")
        dat_file = DatFile.objects.get(
            platform=self.platform, is_primary=True
        )
        self.assertEqual(dat_file.source, DatFile.Source.MANUAL)
        self.assertEqual(dat_file.machines.count(), 1)


class PlatformFormatTests(TestCase):
    def make_platform(self, name, extensions):
        return Platform.objects.create(name=name, extensions=extensions)

    def test_default_import_format_is_zip(self):
        platform = self.make_platform("Format Default", ".nes")

        self.assertEqual(platform.import_format, "zip")
        self.assertEqual(platform.compression_level, 6)

    def test_import_formats_depend_on_platform_extensions(self):
        from apps.platforms.formats import available_import_formats

        self.assertEqual(
            available_import_formats(".nes"), ["zip", "7z"]
        )
        self.assertEqual(
            available_import_formats(".cue,.bin"),
            ["zip", "7z", "chd"],
        )
        self.assertEqual(
            available_import_formats(".iso"),
            ["zip", "7z", "chd", "cso", "zso"],
        )

    def test_disc_import_formats_depend_on_platform_extensions(self):
        from apps.platforms.formats import available_disc_import_formats

        self.assertEqual(
            available_disc_import_formats(".cue,.bin"),
            ["", "zip", "7z", "chd"],
        )
        self.assertEqual(
            available_disc_import_formats(".iso"),
            ["", "zip", "7z", "chd", "cso", "zso"],
        )
        self.assertEqual(
            available_disc_import_formats(".zip,.7z,.chd"),
            ["", "zip", "7z", "chd"],
        )

    def test_disc_and_rom_formats_are_applied_per_payload_type(self):
        platform = self.make_platform(
            "Format Mixed", ".sfc,.iso"
        )
        platform.import_format = "zip"
        platform.disc_import_format = "cso"
        platform.save()

        self.assertEqual(platform.import_format_for(False), "zip")
        self.assertEqual(platform.import_format_for(True), "cso")
        self.assertEqual(platform.import_suffix_for(False), ".zip")
        self.assertEqual(platform.import_suffix_for(True), ".cso")

        platform.disc_import_format = ""
        platform.save(update_fields=["disc_import_format"])
        self.assertEqual(platform.import_format_for(True), "zip")

    def test_cartridge_platforms_accept_archives_but_not_disc_images(self):
        platform = self.make_platform(
            "Format NES", ".nes,.unf,.fds"
        )

        supported = platform.extension_list

        self.assertIn(".zip", supported)
        self.assertIn(".7z", supported)
        self.assertNotIn(".chd", supported)
        self.assertNotIn(".zso", supported)
        self.assertNotIn(".iso", supported)

    def test_iso_platforms_accept_chd_and_zso(self):
        platform = self.make_platform("Format PS2", ".iso,.bin")

        supported = platform.extension_list

        self.assertIn(".zip", supported)
        self.assertIn(".7z", supported)
        self.assertIn(".chd", supported)
        self.assertIn(".cso", supported)
        self.assertIn(".zso", supported)

    def test_cue_based_platforms_accept_chd_without_zso(self):
        platform = self.make_platform(
            "Format Dreamcast", ".gdi,.cdi,.cue"
        )

        supported = platform.extension_list

        self.assertIn(".chd", supported)
        self.assertNotIn(".zso", supported)

    def test_platforms_without_extensions_keep_accepting_everything(self):
        platform = self.make_platform("Format Any", "")

        self.assertEqual(platform.extension_list, [])

    def test_explicit_compressed_extensions_are_not_duplicated(self):
        platform = self.make_platform("Format Arcade", ".zip,.7z,.chd")

        self.assertEqual(
            platform.extension_list, [".zip", ".7z", ".chd"]
        )

    def test_extensions_are_normalised(self):
        platform = self.make_platform("Format Upper", "NES, .ZIP")

        self.assertEqual(platform.native_extension_list, [".nes", ".zip"])
        self.assertEqual(platform.extension_list, [".nes", ".zip", ".7z"])


class PlatformRommSyncViewTests(TestCase):
    def setUp(self):
        from apps.core.models import AppSetting

        self.user = get_user_model().objects.create_user(
            username="romm-sync", password="secret"
        )
        self.client.force_login(self.user)
        app_settings = AppSetting.get_solo()
        app_settings.romm_url = "http://romm:8080"
        app_settings.romm_api_key = "key"
        app_settings.save(update_fields=["romm_url", "romm_api_key"])
        self.platform = Platform.objects.get(slug="snes")
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])

    def test_sync_page_renders_the_options(self):
        response = self.client.get(reverse("platforms:sync_romm"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dry run")
        self.assertContains(response, "Create missing games")
        self.assertContains(response, "RomM synchronisation")

    @patch("apps.core.tasks.start_romm_sync", return_value=(None, True))
    def test_sync_page_passes_options_and_platform(self, start):
        response = self.client.post(
            reverse("platforms:sync_romm"),
            {
                "platform": str(self.platform.pk),
                "import_games": "on",
                "update_metadata": "on",
                "link_files": "on",
                "dry_run": "on",
            },
        )

        self.assertRedirects(response, reverse("platforms:sync_romm"))
        start.assert_called_once_with(
            self.user,
            options={
                "import_games": True,
                "update_metadata": True,
                "link_files": True,
                "dry_run": True,
            },
            platform_id=self.platform.pk,
        )
