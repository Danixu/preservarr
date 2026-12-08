from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.models import AppSetting


class AuthenticatedTestCase(TestCase):
    """Base class for views protected by the login middleware."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.client.force_login(self.user)


class BootstrapAdminTests(TestCase):
    def test_default_admin_is_created_after_migrations(self):
        self.assertTrue(
            get_user_model().objects.filter(username="admin", is_superuser=True).exists()
        )


class DashboardTests(AuthenticatedTestCase):
    def test_dashboard_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("core:home"))
        self.assertRedirects(
            response, f"{reverse('core:login')}?next={reverse('core:home')}"
        )

    def test_dashboard_renders(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Preservarr")

    def test_health_endpoint(self):
        response = self.client.get(reverse("core:health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertTrue(response.json()["database"])


class SettingsTests(AuthenticatedTestCase):
    def test_settings_page_renders(self):
        response = self.client.get(reverse("core:settings"))
        self.assertEqual(response.status_code, 200)

    def test_settings_update(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "My Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "light",
                "log_level": "debug",
                "rename_files": "on",
            },
        )
        self.assertRedirects(response, reverse("core:settings"))
        settings_obj = AppSetting.get_solo()
        self.assertEqual(settings_obj.instance_name, "My Preservarr")
        self.assertEqual(settings_obj.theme, "light")
        self.assertTrue(settings_obj.rename_files)

    def test_singleton_is_always_pk_one(self):
        first = AppSetting.get_solo()
        second = AppSetting.get_solo()
        self.assertEqual(first.pk, 1)
        self.assertEqual(second.pk, 1)
        self.assertEqual(AppSetting.objects.count(), 1)


class RegionPrioritySettingsTests(AuthenticatedTestCase):
    def test_region_order_is_saved(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "regions_order": "spain,europe,usa",
            },
        )
        self.assertRedirects(response, reverse("core:settings"))
        self.assertEqual(
            AppSetting.get_solo().one_game_one_rom_regions,
            ["spain", "europe", "usa"],
        )
