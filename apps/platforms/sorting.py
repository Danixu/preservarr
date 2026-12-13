"""Ordering helpers for the platform lists."""

from __future__ import annotations

from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

SORT_MANUFACTURER = "manufacturer"
SORT_NAME = "name"

PLATFORM_SORT_CHOICES = [
    (SORT_MANUFACTURER, _("Manufacturer")),
    (SORT_NAME, _("Name (A-Z)")),
]


def normalize_platform_sort(value: str | None) -> str:
    """Return a supported sort key, defaulting to the existing grouping."""
    if value == SORT_NAME:
        return SORT_NAME
    return SORT_MANUFACTURER


def platform_order_fields(sort: str | None, *, managed_first: bool = False):
    """Return ``order_by`` fields for the requested platform sort."""
    prefix: tuple = ("-managed",) if managed_first else ()
    if normalize_platform_sort(sort) == SORT_NAME:
        return prefix + (Lower("name"), "sort_order", "pk")
    return prefix + ("sort_order", Lower("name"), "pk")
