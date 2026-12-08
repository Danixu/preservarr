from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from apps.platforms.models import Platform


class PlatformCatalogTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.client.force_login(self.user)

    def test_romm_catalog_is_loaded_by_migrations(self):
        self.assertGreaterEqual(Platform.objects.count(), 450)
        nes = Platform.objects.get(slug="nes")
        self.assertEqual(nes.name, "Nintendo Entertainment System")
        self.assertEqual(nes.folder_name, "nes")
        self.assertFalse(nes.managed)
        self.assertTrue(nes.icon)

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

    def test_platform_list_only_shows_managed_platforms(self):
        managed = Platform.objects.get(slug="nes")
        managed.managed = True
        managed.save(update_fields=["managed"])

        response = self.client.get(reverse("platforms:list"))
        self.assertContains(response, "Nintendo Entertainment System")
        self.assertNotContains(response, "Atari 2600")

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

    @patch("apps.platforms.views.sync_platform_dat")
    def test_platform_dat_sync_button(self, sync_platform):
        Platform.objects.filter(slug="nes").update(managed=True)
        sync_platform.return_value = {
            "platform": "Test",
            "slug": "test",
            "status": "updated",
            "entries": 10,
            "error": None,
        }
        response = self.client.post(
            reverse("platforms:sync_dats"),
            {"next": reverse("platforms:list")},
        )
        self.assertRedirects(response, reverse("platforms:list"))
        self.assertTrue(sync_platform.called)

    def test_platform_dat_sync_requires_post(self):
        response = self.client.get(reverse("platforms:sync_dats"))
        self.assertEqual(response.status_code, 405)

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
