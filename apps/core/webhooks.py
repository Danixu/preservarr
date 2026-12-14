"""Delivery of in-app notifications to external webhooks."""

from __future__ import annotations

import json
import smtplib
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.core.models import Notification, Webhook, WebhookDelivery
from apps.core.outbound import open_url, read_limited

LEVEL_RANK = {
    Notification.Level.INFO: 0,
    Notification.Level.SUCCESS: 1,
    Notification.Level.WARNING: 2,
    Notification.Level.ERROR: 3,
}
MAX_ATTEMPTS = 3
RETRY_DELAYS = (60, 300, 900)


def _accepts_alert(webhook: Webhook, notification: Notification) -> bool:
    """Health alerts can be limited per webhook; other notifications always pass."""
    from apps.core.health import ALERT_TYPES

    if notification.category not in ALERT_TYPES:
        return True
    selected = webhook.alert_types or []
    return not selected or notification.category in selected


def queue_notification_deliveries(notification: Notification) -> int:
    """Create delivery rows for every enabled webhook that accepts the level."""
    rank = LEVEL_RANK.get(notification.level, 0)
    webhooks = [
        webhook
        for webhook in Webhook.objects.filter(enabled=True)
        if LEVEL_RANK.get(webhook.min_level, 0) <= rank
        and _accepts_alert(webhook, notification)
    ]
    if not webhooks:
        return 0
    deliveries = [
        WebhookDelivery(webhook=webhook, notification=notification)
        for webhook in webhooks
    ]
    WebhookDelivery.objects.bulk_create(
        deliveries, ignore_conflicts=True, batch_size=100
    )
    return len(deliveries)


def _payload(webhook: Webhook, notification: Notification) -> dict:
    created = notification.created_at.isoformat()
    if webhook.kind == Webhook.Kind.DISCORD:
        return {
            "content": f"**{notification.title}**\n{notification.message}".strip(),
        }
    if webhook.kind == Webhook.Kind.TELEGRAM:
        return {
            "chat_id": webhook.chat_id,
            "text": f"{notification.title}\n{notification.message}".strip(),
            "disable_web_page_preview": True,
        }
    return {
        "event": "notification",
        "title": notification.title,
        "message": notification.message,
        "level": notification.level,
        "url": notification.url,
        "created_at": created,
    }


def _post_json(webhook: Webhook, payload: dict) -> None:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
    }
    if webhook.secret:
        headers["X-Preservarr-Secret"] = webhook.secret
    request = Request(
        webhook.url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with open_url(
        request,
        timeout=int(getattr(settings, "PRESERVARR_WEBHOOK_TIMEOUT", 10)),
    ) as response:
        read_limited(response, 1024 * 1024)


def _send_email(webhook: Webhook, notification: Notification) -> None:
    from django.core.mail import send_mail

    if not webhook.email:
        raise ValueError("The email webhook has no destination address.")
    send_mail(
        f"[{settings.PRESERVARR_VERSION}] {notification.title}",
        notification.message or notification.title,
        settings.DEFAULT_FROM_EMAIL,
        [webhook.email],
        fail_silently=False,
    )


def deliver(delivery: WebhookDelivery, *, now=None) -> bool:
    """Send one queued delivery, updating its status and retry schedule."""
    now = now or timezone.now()
    delivery.status = WebhookDelivery.Status.SENDING
    delivery.attempts += 1
    delivery.save(update_fields=["status", "attempts"])
    try:
        if delivery.webhook.kind == Webhook.Kind.EMAIL:
            _send_email(delivery.webhook, delivery.notification)
        else:
            _post_json(
                delivery.webhook,
                _payload(delivery.webhook, delivery.notification),
            )
    except (
        HTTPError,
        URLError,
        OSError,
        ValueError,
        smtplib.SMTPException,
    ) as exc:
        delivery.status = WebhookDelivery.Status.FAILED
        delivery.last_error = str(exc)[:500]
        if delivery.attempts < MAX_ATTEMPTS:
            delivery.status = WebhookDelivery.Status.QUEUED
            delivery.next_attempt_at = now + timedelta(
                seconds=RETRY_DELAYS[
                    min(delivery.attempts - 1, len(RETRY_DELAYS) - 1)
                ]
            )
        delivery.save(
            update_fields=[
                "status",
                "attempts",
                "last_error",
                "next_attempt_at",
            ]
        )
        return False

    delivery.status = WebhookDelivery.Status.SUCCESS
    delivery.last_error = ""
    delivery.next_attempt_at = None
    delivery.delivered_at = now
    delivery.save(
        update_fields=[
            "status",
            "last_error",
            "next_attempt_at",
            "delivered_at",
        ]
    )
    return True


def recover_stuck_deliveries(now=None) -> int:
    """Requeue deliveries left in sending state by an interrupted worker."""
    now = now or timezone.now()
    cutoff = now - timedelta(minutes=10)
    return WebhookDelivery.objects.filter(
        status=WebhookDelivery.Status.SENDING,
        created_at__lt=cutoff,
    ).update(status=WebhookDelivery.Status.QUEUED, next_attempt_at=now)


def process_pending(limit: int = 20, *, now=None) -> int:
    """Process due deliveries, returning how many were attempted."""
    now = now or timezone.now()
    recover_stuck_deliveries(now)
    deliveries = list(
        WebhookDelivery.objects.select_related("webhook", "notification")
        .filter(
            status=WebhookDelivery.Status.QUEUED,
        )
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .order_by("created_at")[:limit]
    )
    for delivery in deliveries:
        deliver(delivery, now=now)
    return len(deliveries)
