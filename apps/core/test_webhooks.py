from datetime import timedelta
from unittest.mock import patch
from urllib.error import URLError

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.forms import WebhookForm
from apps.core.models import Notification, Webhook, WebhookDelivery
from apps.core.webhooks import deliver, process_pending


class WebhookDeliveryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="webhook-user", password="secret"
        )
        self.webhook = Webhook.objects.create(
            name="Test webhook",
            kind=Webhook.Kind.GENERIC,
            url="https://example.test/hook",
            min_level=Notification.Level.INFO,
        )

    def test_notification_queues_a_delivery(self):
        notification = Notification.objects.create(
            user=self.user,
            title="Task finished",
            message="Everything is ready.",
            level=Notification.Level.SUCCESS,
        )

        delivery = WebhookDelivery.objects.get(
            webhook=self.webhook, notification=notification
        )
        self.assertEqual(delivery.status, WebhookDelivery.Status.QUEUED)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
    )
    def test_email_webhook_delivers_a_message(self):
        webhook = Webhook.objects.create(
            name="Email alerts",
            kind=Webhook.Kind.EMAIL,
            email="alerts@example.test",
            min_level=Notification.Level.INFO,
        )
        notification = Notification.objects.create(
            user=self.user,
            title="Backup finished",
            message="The backup is ready.",
        )

        delivery = WebhookDelivery.objects.get(
            webhook=webhook, notification=notification
        )
        self.assertTrue(deliver(delivery))

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("alerts@example.test", mail.outbox[0].to)
        self.assertIn("Backup finished", mail.outbox[0].subject)

    def test_email_webhook_requires_an_address(self):
        form = WebhookForm(
            data={
                "name": "Broken email",
                "kind": Webhook.Kind.EMAIL,
                "url": "",
                "email": "",
                "min_level": Notification.Level.INFO,
                "enabled": "on",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_minimum_level_filters_deliveries(self):
        self.webhook.min_level = Notification.Level.WARNING
        self.webhook.save(update_fields=["min_level"])

        Notification.objects.create(
            user=self.user,
            title="Info message",
            level=Notification.Level.INFO,
        )
        self.assertEqual(WebhookDelivery.objects.count(), 0)

        warning = Notification.objects.create(
            user=self.user,
            title="Warning message",
            level=Notification.Level.WARNING,
        )
        self.assertTrue(
            WebhookDelivery.objects.filter(notification=warning).exists()
        )

    @patch("apps.core.webhooks._post_json")
    def test_delivery_marks_success(self, post_json):
        notification = Notification.objects.create(
            user=self.user, title="Deliver me"
        )
        delivery = WebhookDelivery.objects.get(notification=notification)

        self.assertTrue(deliver(delivery))

        delivery.refresh_from_db()
        self.assertEqual(delivery.status, WebhookDelivery.Status.SUCCESS)
        self.assertEqual(delivery.attempts, 1)
        self.assertIsNotNone(delivery.delivered_at)
        post_json.assert_called_once()

    @patch("apps.core.webhooks._post_json", side_effect=URLError("offline"))
    def test_delivery_retries_after_a_transient_error(self, post_json):
        notification = Notification.objects.create(
            user=self.user, title="Retry me"
        )
        delivery = WebhookDelivery.objects.get(notification=notification)

        self.assertFalse(deliver(delivery))

        delivery.refresh_from_db()
        self.assertEqual(delivery.status, WebhookDelivery.Status.QUEUED)
        self.assertEqual(delivery.attempts, 1)
        self.assertIn("offline", delivery.last_error)
        self.assertIsNotNone(delivery.next_attempt_at)
        self.assertGreater(delivery.next_attempt_at, timezone.now())

    @patch("apps.core.webhooks._post_json")
    def test_pending_only_sends_due_deliveries(self, post_json):
        notification = Notification.objects.create(
            user=self.user, title="Pending"
        )
        delivery = WebhookDelivery.objects.get(notification=notification)
        delivery.next_attempt_at = timezone.now() + timedelta(hours=1)
        delivery.save(update_fields=["next_attempt_at"])

        self.assertEqual(process_pending(), 0)
        post_json.assert_not_called()

    def test_settings_page_lists_webhooks(self):
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.client.force_login(self.user)

        response = self.client.get(reverse("core:settings"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Test webhook")
        self.assertContains(response, reverse("core:webhook_add"))

    def test_telegram_requires_chat_id(self):
        form = WebhookForm(
            data={
                "name": "Telegram",
                "kind": Webhook.Kind.TELEGRAM,
                "url": "https://api.telegram.org/botTOKEN/sendMessage",
                "min_level": Notification.Level.INFO,
                "enabled": "on",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("chat_id", form.errors)
