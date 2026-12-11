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


def is_region_language_tag(value: str) -> bool:
    part = value.strip().casefold()
    return bool(part) and (part in _REGION_FLAGS or part in _LANGUAGE_FLAGS)


def _strip_region_language_tags(match: re.Match) -> str:
    inner = match.group(0)[1:-1]
    parts = inner.split(",")
    if parts and all(is_region_language_tag(part) for part in parts):
        return " "
    return f" {inner} "


def normalize_loose_title(value: str) -> str:
    """Loose title key: strip every tag, keeping only the base words."""
    value = TAG_RE.sub(" ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return " ".join(value.split())


def normalize_regional_title(value: str) -> str:
    """Title key for 1G1R regional grouping.

    Region and language tags are removed; revisions, publisher tags and
    edition qualifiers are kept so the separate version filter can decide
    which build of the selected region to keep.
    """
    value = TAG_RE.sub(_strip_region_language_tags, value)
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return " ".join(value.split())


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


_VERSION_FLAGS = {
    "proto",
    "prototype",
    "beta",
    "demo",
    "sample",
    "alt",
    "fixed",
    "hack",
    "kiosk",
}
_VERSION_RE = re.compile(
    r"^(rev|revision|version|proto|prototype|beta|demo|sample|alt|fixed|hack|kiosk)\b"
)


def is_version_tag(value: str) -> bool:
    """Whether a tag identifies a build of the same release."""
    part = value.strip().casefold()
    if not part:
        return False
    if part in _VERSION_FLAGS:
        return True
    if _VERSION_RE.match(part):
        return True
    if re.match(r"^v\d+[a-z0-9.]*$", part):
        return True
    if re.match(r"^\d{4}-\d{2}-\d{2}$", part):
        return True
    return False


def _strip_version_tags(match: re.Match) -> str:
    inner = match.group(0)[1:-1]
    parts = inner.split(",")
    if parts and all(is_version_tag(part) for part in parts):
        return " "
    return f" {inner} "


def normalize_version_title(value: str) -> str:
    """Title key for grouping prototypes, revisions and alternate builds.

    Region, language, publisher and edition tags are kept so a European
    prototype never groups with an American retail release or with a
    different publisher's build.
    """
    value = TAG_RE.sub(_strip_version_tags, value)
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return " ".join(value.split())


def version_group_key(title: str) -> str:
    return normalize_version_title(title) or title.casefold()


def version_rank(title: str) -> tuple[int, float, str]:
    """Preference order inside a version group.

    A final release wins over a revision, a revision over a prototype and a
    prototype over an alternate/hacked build. Within the same kind the highest
    number wins, so ``Proto 3`` is preferred over ``Proto 1``.
    """
    lowered = title.casefold()
    tags = [
        match.group(0)[1:-1]
        for match in TAG_RE.finditer(title)
    ]
    kind = 0
    for tag in tags:
        for part in tag.split(","):
            part = part.strip().casefold()
            if not part:
                continue
            if part in {"proto", "prototype", "beta", "demo", "sample"} or re.match(
                r"^(proto|prototype|beta|demo|sample)\b", part
            ):
                kind = max(kind, 2)
            elif part in {"alt", "fixed", "hack", "kiosk"} or re.match(
                r"^(alt|fixed|hack|kiosk)\b", part
            ):
                kind = max(kind, 3)
            elif _VERSION_RE.match(part) or re.match(
                r"^v\d+[a-z0-9.]*$", part
            ):
                kind = max(kind, 1)
    numbers = []
    for tag in tags:
        for number in re.findall(r"\d+(?:\.\d+)?", tag):
            try:
                numbers.append(float(number))
            except ValueError:
                pass
    return (kind, -max(numbers) if numbers else 0, lowered)


def variant_group_key(variant_group: str, title: str) -> str:
    """Group key used by 1G1R for regional variants of the same release.

    Retool's group already represents a known clone family, so it is used as
    is. Entries outside a clone list still group regional revisions by their
    title, while edition qualifiers such as ``(Retro-Bit Generations)`` keep
    the release separate.
    """
    if variant_group:
        return variant_group
    regional = normalize_regional_title(title)
    if regional:
        return f"title:{regional}"
    return f"name:{title}"


__all__ = [
    "TAG_RE",
    "is_flag_tag",
    "is_region_language_tag",
    "is_variant_flag",
    "is_version_tag",
    "normalize_dat_title",
    "normalize_loose_title",
    "normalize_regional_title",
    "normalize_variant_title",
    "normalize_version_title",
    "variant_group_key",
    "version_group_key",
    "version_rank",
]
