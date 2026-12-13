from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class MetricsViewTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="metrics-admin",
            password="secret",
            is_staff=True,
        )
        self.editor = get_user_model().objects.create_user(
            username="metrics-editor", password="secret"
        )

    def test_administrator_can_open_metrics(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:metrics"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Library status")
        self.assertContains(response, "Download queue")
        self.assertContains(response, "DAT coverage")
        self.assertContains(response, "External notifications")

    def test_editor_cannot_open_metrics(self):
        self.client.force_login(self.editor)

        response = self.client.get(reverse("core:metrics"))

        self.assertEqual(response.status_code, 403)
