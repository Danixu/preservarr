"""Small cache-backed login and second-factor throttles."""

from __future__ import annotations

import time

from django.conf import settings
from django.core.cache import cache

from apps.core.models import UserProfile


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.META.get("REMOTE_ADDR", "") or "unknown"


def _key(scope: str, identifier: str) -> str:
    return f"preservarr:security:{scope}:{identifier}"


def _load(key: str, window: int) -> dict:
    data = cache.get(key)
    now = time.time()
    if not data or now - float(data.get("since", 0)) > window:
        data = {"count": 0, "since": now}
    return data


def login_identifier(request) -> str:
    username = (request.POST.get("username") or "").strip().casefold()
    return f"{_client_ip(request)}:{username}"


def is_login_locked(request) -> bool:
    data = _load(
        _key("login", login_identifier(request)),
        settings.PRESERVARR_LOGIN_WINDOW_SECONDS,
    )
    return data["count"] >= settings.PRESERVARR_LOGIN_MAX_ATTEMPTS


def record_login_failure(request) -> None:
    key = _key("login", login_identifier(request))
    data = _load(key, settings.PRESERVARR_LOGIN_WINDOW_SECONDS)
    data["count"] += 1
    cache.set(key, data, timeout=settings.PRESERVARR_LOGIN_WINDOW_SECONDS)


def clear_login_failures(request) -> None:
    cache.delete(_key("login", login_identifier(request)))


def two_factor_identifier(request, user) -> str:
    return f"{_client_ip(request)}:{user.pk}"


def is_2fa_locked(request, user) -> bool:
    data = _load(
        _key("2fa", two_factor_identifier(request, user)),
        settings.PRESERVARR_2FA_WINDOW_SECONDS,
    )
    return data["count"] >= settings.PRESERVARR_2FA_MAX_ATTEMPTS


def record_2fa_failure(request, user) -> None:
    key = _key("2fa", two_factor_identifier(request, user))
    data = _load(key, settings.PRESERVARR_2FA_WINDOW_SECONDS)
    data["count"] += 1
    cache.set(key, data, timeout=settings.PRESERVARR_2FA_WINDOW_SECONDS)


def clear_2fa_failures(request, user) -> None:
    cache.delete(_key("2fa", two_factor_identifier(request, user)))


def device_label(user_agent: str) -> str:
    text = (user_agent or "").casefold()
    if "firefox" in text:
        return "Firefox"
    if "edg/" in text or "edge" in text:
        return "Edge"
    if "chrome" in text or "chromium" in text:
        return "Chrome"
    if "safari" in text:
        return "Safari"
    if "curl" in text:
        return "curl"
    return (user_agent or "Unknown device")[:80]


def session_metadata(request) -> dict:
    from django.utils import timezone

    return {
        "preservarr_session_ip": _client_ip(request),
        "preservarr_session_device": device_label(
            request.META.get("HTTP_USER_AGENT", "")
        ),
        "preservarr_session_last_seen": timezone.now().isoformat(),
    }


def touch_session(request) -> None:
    """Record IP/device/last-seen without writing the session every request."""
    if not request.user.is_authenticated:
        return
    from datetime import datetime, timedelta

    from django.utils import timezone

    session = request.session
    last = session.get("preservarr_session_last_seen")
    now = timezone.now()
    if last:
        try:
            previous = datetime.fromisoformat(last)
            if now - previous < timedelta(minutes=5):
                return
        except (TypeError, ValueError):
            pass
    for key, value in session_metadata(request).items():
        session[key] = value
    session.modified = True


def delete_user_sessions(user, *, keep_key: str | None = None) -> int:
    """Delete every database session belonging to ``user``.

    ``keep_key`` preserves one session (normally the current request) so it
    can be rotated instead of being killed.
    """
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    removed = 0
    sessions = Session.objects.filter(expire_date__gte=timezone.now())
    for session in sessions.iterator():
        try:
            data = session.get_decoded()
        except Exception:
            continue
        if str(data.get("_auth_user_id")) != str(user.pk):
            continue
        if keep_key and session.session_key == keep_key:
            continue
        session.delete()
        removed += 1
    return removed


def rotate_session_after_credential_change(request, user) -> None:
    """Sign out other sessions and rotate the current session key."""
    from django.contrib.auth import update_session_auth_hash

    delete_user_sessions(
        user, keep_key=request.session.session_key
    )
    update_session_auth_hash(request, user)


def user_is_admin(user) -> bool:
    try:
        return user.preservarr_profile.role == UserProfile.Role.ADMIN
    except UserProfile.DoesNotExist:
        return bool(user.is_superuser or user.is_staff)
