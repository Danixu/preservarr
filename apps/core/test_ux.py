from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.models import Notification, SavedView, UserProfile
from apps.core.tasks import notify
from apps.history.models import HistoryEvent


class StaticAssetVersionTests(TestCase):
    def test_static_storage_uses_manifest_and_minification(self):
        from django.contrib.staticfiles.storage import staticfiles_storage

        from apps.core.storage import MinifyingManifestStaticFilesStorage

        self.assertIsInstance(
            staticfiles_storage, MinifyingManifestStaticFilesStorage
        )

    def test_static_assets_use_the_configured_storage(self):
        user = get_user_model().objects.create_user(
            username="asset-version", password="secret"
        )
        self.client.force_login(user)

        response = self.client.get(reverse("core:profile"))

        self.assertContains(response, "css/preservarr")
        self.assertContains(response, "js/preservarr")


class SavedViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="saved-view", password="secret"
        )
        self.client.force_login(self.user)

    def test_save_apply_and_delete_a_view(self):
        response = self.client.post(
            reverse("core:saved_view_create"),
            {
                "name": "My logins",
                "path": reverse("history:list"),
                "query": "event_type=login",
            },
        )

        self.assertRedirects(
            response, f"{reverse('history:list')}?event_type=login"
        )
        saved = SavedView.objects.get(user=self.user)
        page = self.client.get(reverse("history:list"))
        self.assertContains(page, "My logins")

        response = self.client.post(
            reverse("core:saved_view_delete", args=[saved.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(SavedView.objects.filter(pk=saved.pk).exists())

    def test_views_are_per_user(self):
        other = get_user_model().objects.create_user(
            username="other-view", password="secret"
        )
        SavedView.objects.create(
            user=other, name="Private view", path=reverse("history:list")
        )

        page = self.client.get(reverse("history:list"))

        self.assertNotContains(page, "Private view")


class HistoryFilterTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="history-filter", password="secret"
        )
        self.client.force_login(self.user)
        HistoryEvent.objects.create(
            event_type=HistoryEvent.EventType.LOGIN,
            user=self.user,
            message="Signed in",
        )
        HistoryEvent.objects.create(
            event_type=HistoryEvent.EventType.SCANNED,
            user=self.user,
            message="Scan finished",
        )

    def test_history_can_be_filtered_by_event_type(self):
        response = self.client.get(
            reverse("history:list"), {"event_type": "login"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Signed in")
        self.assertNotContains(response, "Scan finished")

    def test_history_supports_per_page_selector(self):
        response = self.client.get(
            reverse("history:list"), {"per_page": "25"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["paginator"].per_page, 25)
        self.assertContains(response, "Per page")


class NotificationPreferenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="preferences", password="secret"
        )
        UserProfile.objects.get_or_create(user=self.user)

    def test_health_and_api_notifications_can_be_disabled(self):
        profile = self.user.preservarr_profile
        profile.notify_health = False
        profile.notify_api = False
        profile.save(update_fields=["notify_health", "notify_api"])

        self.assertIsNone(
            notify(self.user, "Health", category="disk")
        )
        self.assertIsNone(
            notify(self.user, "API", category="api")
        )
        self.assertEqual(Notification.objects.count(), 0)

    def test_other_notifications_are_not_filtered(self):
        profile = self.user.preservarr_profile
        profile.notify_health = False
        profile.notify_api = False
        profile.save(update_fields=["notify_health", "notify_api"])

        notification = notify(self.user, "Job finished")

        self.assertIsNotNone(notification)
        self.assertEqual(Notification.objects.count(), 1)

    def test_profile_form_saves_preferences(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("core:profile"),
            {"action": "notification_preferences"},
        )

        self.assertRedirects(response, reverse("core:profile"))
        profile = self.user.preservarr_profile
        profile.refresh_from_db()
        self.assertFalse(profile.notify_health)
        self.assertFalse(profile.notify_api)
