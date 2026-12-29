from django import template
from django.utils.translation import gettext

from apps.games.regions import REGION_LABELS

register = template.Library()

BADGE_MAP = {
    "owned": "success",
    "imported": "success",
    "completed": "success",
    "enabled": "success",
    "ok": "success",
    "downloading": "info",
    "waiting_import": "warning",
    "importing": "accent",
    "queued": "info",
    "running": "info",
    "monitored": "info",
    "valid": "success",
    "skipped": "warning",
    "missing": "warning",
    "pending": "warning",
    "partial": "warning",
    "unsupported": "warning",
    "unverified": "muted",
    "invalid": "danger",
    "failed": "danger",
    "error": "danger",
    "disabled": "danger",
    "ignored": "muted",
    "scanned": "accent",
    "torrent": "accent",
    "direct": "accent",
    "login": "info",
    "administrator": "accent",
    "editor": "info",
    "viewer": "muted",
    "administrador": "accent",
    "lector": "muted",
}


@register.filter
def value_of(obj, field):
    """Resolve ``field`` (supports dots) on ``obj``, preferring display methods."""
    if not field:
        return obj
    current = obj
    for part in field.split("."):
        if current is None:
            return ""
        current = getattr(current, part, None)
    if current is None:
        return ""
    return current


@register.filter
def display_of(obj, field):
    """Return ``get_FIELD_display()`` when available, otherwise the value."""
    if not field:
        return obj
    root = field.split(".")[0]
    display = getattr(obj, f"get_{root}_display", None)
    if callable(display) and "." not in field:
        return display()
    return value_of(obj, field)


@register.filter
def widget_name(bound_field):
    return bound_field.field.widget.__class__.__name__


@register.filter
def badge_class(value):
    return BADGE_MAP.get(str(value).strip().lower(), "muted")


@register.filter
def chd_codec_label(value):
    from apps.platforms.formats import CHD_CODEC_CHOICES

    label = dict(CHD_CODEC_CHOICES).get(str(value))
    return gettext(str(label)) if label is not None else str(value).upper()


@register.filter
def region_label(value):
    label = REGION_LABELS.get(str(value).strip().lower())
    return gettext(label) if label else str(value).title()


@register.filter
def human_bytes(value):
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "—"
    if size <= 0:
        return "0 B"
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    if index == 0:
        return f"{int(size)} {units[index]}"
    return f"{size:.1f} {units[index]}"


@register.filter
def percentage(value):
    try:
        return min(100, max(0, float(value)))
    except (TypeError, ValueError):
        return 0


@register.simple_tag(takes_context=True)
def nav_class(context, *namespaces):
    request = context.get("request")
    if not request or not hasattr(request, "resolver_match"):
        return ""
    match = request.resolver_match
    if match and match.namespace in namespaces:
        return "active"
    return ""


@register.simple_tag(takes_context=True)
def exact_nav_class(context, url_name):
    request = context.get("request")
    if not request or not hasattr(request, "resolver_match"):
        return ""
    match = request.resolver_match
    if match and match.url_name == url_name:
        return "active"
    return ""
