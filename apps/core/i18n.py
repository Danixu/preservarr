"""Django gettext helpers and automatic HTML translation.

Translations live in the standard ``locale/<language>/LC_MESSAGES``
directories as ``.po`` sources and compiled ``.mo`` catalogs.  The HTML helper
keeps the existing convenience of translating plain template text without
wrapping every string in ``{% trans %}``, but all lookups go through Django's
gettext implementation.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.utils import translation

LOCALE_DIR = Path(settings.BASE_DIR) / "locale"
PLACEHOLDER_RE = re.compile(r"(\{\{.*?\}\})", re.DOTALL)
ATTRIBUTE_RE = re.compile(
    r'(placeholder|title|aria-label|data-tooltip)="([^"]*)"'
)
RAW_TAGS = {"script", "style", "pre", "code"}

JS_KEYS = (
    "Queued",
    "Downloading",
    "Completed",
    "Skipped",
    "Failed",
    "Owned",
    "Monitored",
    "Unmonitored",
    "Monitored — click to stop monitoring",
    "Unmonitored — click to monitor",
    "Missing",
    "Ignored",
    "Pending",
    "Checking…",
    "Done",
    "No releases",
    "Error",
    "Download",
    "Delete",
    "Retry",
    "selected",
    "Send to qBittorrent",
    "Already in queue",
    "Working…",
    "Checking",
    "Search finished.",
    "Search failed.",
    "Waiting for the worker…",
    "Connection lost; retrying…",
    "No releases found",
    "Search finished",
    "Item",
    "Reuse existing torrent",
    "Add this file to the existing torrent",
    "Open the release description",
    "In torrent:",
    "This game already has downloads in the queue. Matching files are marked; other files can reuse the same torrent.",
)


def normalize_language(value: str | None) -> str:
    value = (value or "").replace("_", "-").lower()
    return value.split("-", 1)[0] if value else ""


def available_languages() -> list[tuple[str, str]]:
    return list(getattr(settings, "LANGUAGES", [("en", "English")]))


def _po_path(language: str) -> Path:
    return (
        LOCALE_DIR
        / normalize_language(language)
        / "LC_MESSAGES"
        / "django.po"
    )


def _mo_path(language: str) -> Path:
    return _po_path(language).with_suffix(".mo")


def _file_version(path: Path) -> int:
    if not getattr(settings, "DEBUG", False):
        return 0
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _po_unescape(value: str) -> str:
    return (
        value.replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace('\\"', '"')
        .replace("\\\\", "\\")
    )


@lru_cache(maxsize=8)
def _catalog_for(language: str, version: int) -> dict[str, str]:
    path = _po_path(language)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}

    catalog: dict[str, str] = {}
    field = None
    msgid = ""
    msgstr = ""
    for line in lines:
        line = line.strip()
        if line.startswith("msgid "):
            if field == "msgstr" and msgid:
                catalog[msgid] = msgstr
            field = "msgid"
            msgid = _po_unescape(line[6:].strip('"'))
            msgstr = ""
        elif line.startswith("msgstr "):
            field = "msgstr"
            msgstr = _po_unescape(line[7:].strip('"'))
        elif line.startswith('"') and field:
            chunk = _po_unescape(line.strip('"'))
            if field == "msgid":
                msgid += chunk
            else:
                msgstr += chunk
    if field == "msgstr" and msgid:
        catalog[msgid] = msgstr
    return catalog


def catalog(language: str) -> dict[str, str]:
    language = normalize_language(language)
    return _catalog_for(language, _file_version(_po_path(language)))


@lru_cache(maxsize=8)
def _patterns_for(language: str, version: int):
    result = []
    for source, translated in _catalog_for(language, version).items():
        if "{%" in source or "{{" not in source:
            continue
        literal = PLACEHOLDER_RE.sub("", source)
        words = re.findall(r"[A-Za-z0-9]+", literal)
        if not words or len(literal.strip()) < 5:
            # A lone placeholder or a very short fragment such as
            # "game{{ count }}" would match arbitrary text as a regex.
            continue
        parts = PLACEHOLDER_RE.split(source)
        regex = "^"
        tokens = []
        for part in parts:
            if PLACEHOLDER_RE.fullmatch(part):
                regex += "(.*?)"
                tokens.append(part)
            else:
                regex += re.escape(part)
        regex += "$"
        try:
            compiled = re.compile(regex, re.DOTALL)
        except re.error:
            continue
        result.append((compiled, tokens, translated))
    return result


def patterns(language: str):
    language = normalize_language(language)
    return _patterns_for(language, _file_version(_po_path(language)))


@lru_cache(maxsize=8192)
def _translate_cached(text: str, language: str, version: int) -> str:
    if language == "en" or not text or not text.strip():
        return text
    stripped = text.strip()
    with translation.override(language):
        exact = translation.gettext(stripped)
    if exact != stripped:
        return text.replace(stripped, exact)

    for regex, tokens, translated in _patterns_for(language, version):
        match = regex.match(stripped)
        if not match:
            continue
        values = dict(zip(tokens, match.groups(), strict=False))
        result = translated
        for token, value in values.items():
            result = result.replace(token, value)
        return text.replace(stripped, result)
    return text


def translate_text(text: str, language: str | None = None) -> str:
    language = normalize_language(language)
    if not language:
        language = "en"
    version = _file_version(_mo_path(language))
    return _translate_cached(text, language, version)


def translate_html(html: str, language: str | None = None) -> str:
    language = normalize_language(language)
    if language == "en" or language == "en-us":
        return html

    result = []
    raw_depth = 0
    for part in re.split(r"(<[^>]+>)", html):
        if not part:
            continue
        if part.startswith("<"):
            tag_match = re.match(r"<\s*/?\s*([a-zA-Z0-9]+)", part)
            tag_name = (
                tag_match.group(1).lower() if tag_match else ""
            )
            if tag_name in RAW_TAGS:
                if part.startswith("</"):
                    raw_depth = max(0, raw_depth - 1)
                elif not part.endswith("/>"):
                    raw_depth += 1
            if raw_depth == 0 and not part.startswith("</"):
                part = ATTRIBUTE_RE.sub(
                    lambda m: (
                        f'{m.group(1)}="{translate_text(m.group(2), language)}"'
                    ),
                    part,
                )
            result.append(part)
            continue
        if raw_depth:
            result.append(part)
        else:
            result.append(translate_text(part, language))
    return "".join(result)


def current_language() -> str:
    return normalize_language(translation.get_language())


def js_translations(language: str | None = None) -> dict[str, str]:
    language = normalize_language(language or current_language())
    if language == "en":
        return {}
    with translation.override(language):
        return {
            key: translation.gettext(key)
            for key in JS_KEYS
            if translation.gettext(key) != key
        }


__all__ = [
    "available_languages",
    "catalog",
    "js_translations",
    "normalize_language",
    "translate_html",
    "translate_text",
]
