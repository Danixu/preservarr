"""Small language helpers around Django's standard gettext setup."""

from __future__ import annotations

from django.conf import settings


def normalize_language(value: str | None) -> str:
    value = (value or "").replace("_", "-").lower()
    return value.split("-", 1)[0] if value else ""


def available_languages() -> list[tuple[str, str]]:
    return list(getattr(settings, "LANGUAGES", [("en", "English")]))


__all__ = ["available_languages", "normalize_language"]
