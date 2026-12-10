"""Title normalisation used to tell truly distinct DAT releases apart."""

from __future__ import annotations

import re

TAG_RE = re.compile(r"[\(\[].*?[\)\]]")

_REGION_FLAGS = {
    "usa",
    "europe",
    "japan",
    "world",
    "asia",
    "china",
    "korea",
    "australia",
    "brazil",
    "canada",
    "france",
    "germany",
    "spain",
    "italy",
    "netherlands",
    "sweden",
    "russia",
    "taiwan",
    "denmark",
    "norway",
    "finland",
    "portugal",
    "poland",
    "mexico",
    "argentina",
    "new zealand",
    "uk",
    "eu",
    "jp",
    "us",
    "kr",
    "tw",
    "cn",
    "hk",
    "au",
    "br",
    "ca",
    "de",
    "fr",
    "es",
    "it",
    "nl",
    "se",
    "ru",
    "pal",
    "ntsc",
}
_LANGUAGE_FLAGS = {
    "en",
    "fr",
    "de",
    "es",
    "it",
    "ja",
    "nl",
    "pt",
    "sv",
    "ru",
    "zh",
    "ko",
    "da",
    "no",
    "fi",
    "pl",
    "cs",
    "hu",
    "tr",
    "ar",
    "he",
    "ca",
}
_OTHER_FLAGS = {
    "unl",
    "unlicensed",
    "aftermarket",
    "pirate",
    "beta",
    "proto",
    "prototype",
    "demo",
    "sample",
    "kiosk",
    "virtual console",
    "classic mini",
    "switch online",
    "e-reader",
    "gamecube",
    "wii",
    "wii u",
    "3ds",
    "ds",
    "nes classic",
    "snes classic",
    "alt",
    "fixed",
    "hack",
    "retro-bit generations",
    "itch.io",
}


def is_flag_tag(value: str) -> bool:
    """Whether a parenthesised tag is a region/revision-style flag."""
    part = value.strip().casefold()
    if not part:
        return False
    if part in _REGION_FLAGS or part in _LANGUAGE_FLAGS:
        return True
    if part in _OTHER_FLAGS:
        return True
    if re.match(r"^(rev|revision|version)\b", part):
        return True
    if re.match(r"^v\d+[a-z0-9.]*$", part):
        return True
    if re.match(r"^(beta|proto|prototype|demo|sample|kiosk)\b", part):
        return True
    if re.match(r"^(nesdev|byte-off) \d{4}(-\d{2})?$", part):
        return True
    if re.match(r"^\d{4}-\d{2}-\d{2}$", part):
        return True
    return False


def _strip_flag_tags(match: re.Match) -> str:
    inner = match.group(0)[1:-1]
    parts = inner.split(",")
    if parts and all(is_flag_tag(part) for part in parts):
        return " "
    # Keep unknown qualifiers: they identify a distinct release, such as
    # "(Namco)" versus "(Tengen)".
    return f" {inner} "


def normalize_dat_title(value: str) -> str:
    """Normalize a title for grouping and DAT-to-catalogue matching.

    Region, language, revision and dump flags are ignored so a ``(Rev 1)`` or
    ``(Europe)`` ROM still belongs to its catalogue game. Unknown qualifiers
    are kept because they can identify a genuinely different release, such as
    the Namco and Tengen versions of Ms. Pac-Man.
    """
    value = TAG_RE.sub(_strip_flag_tags, value)
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return " ".join(value.split())


def is_variant_flag(value: str) -> bool:
    """Whether a tag only describes the region or revision of a release.

    Edition qualifiers such as ``(Retro-Bit Generations)``, ``(Aftermarket)``
    or ``(Virtual Console)`` are deliberately not considered flags here: they
    identify a different release and must stay in the grouping key when 1G1R
    is enabled.
    """
    part = value.strip().casefold()
    if not part:
        return False
    if part in _REGION_FLAGS or part in _LANGUAGE_FLAGS:
        return True
    if re.match(r"^(rev|revision|version)\b", part):
        return True
    if re.match(r"^v\d+[a-z0-9.]*$", part):
        return True
    if re.match(r"^\d{4}-\d{2}-\d{2}$", part):
        return True
    return False


def _strip_variant_tags(match: re.Match) -> str:
    inner = match.group(0)[1:-1]
    parts = inner.split(",")
    if parts and all(is_variant_flag(part) for part in parts):
        return " "
    return f" {inner} "


def normalize_variant_title(value: str) -> str:
    """Normalize a title for 1G1R regional-variant grouping.

    Only region, language and revision tags are removed. Publisher, edition
    and dump qualifiers are kept, so ``(USA)`` and ``(Europe)`` of the same
    release collapse together while ``(Retro-Bit Generations)`` or
    ``(Namco)`` versus ``(Tengen)`` stay separate.
    """
    value = TAG_RE.sub(_strip_variant_tags, value)
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return " ".join(value.split())


def variant_group_key(variant_group: str, title: str) -> str:
    """Group key used by 1G1R for regional variants of the same release.

    Retool's group already represents a known clone family, so it is used as
    is. Entries outside a clone list still group regional revisions by their
    title, while edition qualifiers such as ``(Retro-Bit Generations)`` keep
    the release separate.
    """
    if variant_group:
        return variant_group
    variant = normalize_variant_title(title)
    if variant:
        return f"title:{variant}"
    return f"name:{title}"


__all__ = [
    "TAG_RE",
    "is_flag_tag",
    "is_variant_flag",
    "normalize_dat_title",
    "normalize_variant_title",
    "variant_group_key",
]
