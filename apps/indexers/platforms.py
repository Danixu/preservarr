"""Platform detection for releases returned by indexers.

Indexers name the console in different ways: a MiNERVA path includes the
No-Intro/TOSEC folder (``No-Intro/Nintendo - Nintendo Entertainment System``),
its detail page exposes a ``console`` field, and other providers leave it out.
Using the catalogue aliases keeps automatic searches from downloading a game
for the wrong platform when several systems have a title with the same name.
"""

from __future__ import annotations

import re
from functools import lru_cache

from apps.platforms.catalog import load_catalog, normalize_platform_name


def _tokens(value: str) -> tuple[str, ...]:
    return tuple(normalize_platform_name(value or "").split())


def _contains(haystack: tuple[str, ...], needle: tuple[str, ...]) -> int | None:
    """Start index of ``needle`` inside ``haystack``, or ``None``."""
    if not needle or len(needle) > len(haystack):
        return None
    size = len(needle)
    for index in range(len(haystack) - size + 1):
        if haystack[index : index + size] == needle:
            return index
    return None


@lru_cache(maxsize=1)
def _catalog_aliases() -> tuple[tuple[str, tuple[str, ...]], ...]:
    """(platform slug, alias tokens) for every known platform."""
    rows: list[tuple[str, tuple[str, ...]]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for entry in load_catalog():
        slug = str(entry.get("slug") or "")
        if not slug:
            continue
        values = [entry.get("name"), *entry.get("aliases", [])]
        # The slug is useful for short aliases such as NES, PSX or GBA.
        values.append(slug)
        for value in values:
            tokens = _tokens(str(value or ""))
            if not tokens:
                continue
            key = (slug, tokens)
            if key in seen:
                continue
            seen.add(key)
            rows.append((slug, tokens))
    return tuple(rows)


@lru_cache(maxsize=1)
def _catalog_slugs() -> frozenset[str]:
    return frozenset(
        str(entry.get("slug") or "") for entry in load_catalog()
    )


def detect_platform(*texts: str) -> str:
    """Return the platform slug named by a path, console or tag.

    The longest matching alias wins, so ``Nintendo - Super Nintendo
    Entertainment System`` resolves to SNES instead of matching the NES alias
    inside it. A match covering the whole segment outranks a partial one.
    """
    best: tuple[int, str] | None = None
    for text in texts:
        if not text:
            continue
        segments = (
            text.replace("\\", "/").split("/")
            if "/" in text or "\\" in text
            else [text]
        )
        for segment in segments:
            tokens = _tokens(segment)
            if not tokens:
                continue
            for slug, alias in _catalog_aliases():
                start = _contains(tokens, alias)
                if start is None:
                    continue
                score = len(alias) * 10
                if start == 0:
                    score += 3
                if start + len(alias) == len(tokens):
                    score += 6
                if tuple(tokens) == alias:
                    score += 20
                if best is None or score > best[0]:
                    best = (score, slug)
    return best[1] if best is not None else ""


def platform_alias_tokens(platform) -> tuple[tuple[str, ...], ...]:
    """Names that identify ``platform`` in an indexer, as token tuples."""
    values = {getattr(platform, "name", "") or ""}
    dat_file = getattr(platform, "dat_file", None)
    if dat_file is not None:
        values.add(getattr(dat_file, "name", "") or "")
    slug = getattr(platform, "slug", "")
    for entry in load_catalog():
        if entry.get("slug") != slug:
            continue
        values.add(entry.get("name") or "")
        values.update(entry.get("aliases") or [])
        break
    tokens = {_tokens(value) for value in values}
    tokens.discard(())
    return tuple(tokens)


def best_console(platform, consoles) -> str:
    """Choose the indexer console name that best matches ``platform``."""
    aliases = platform_alias_tokens(platform)
    best: tuple[int, str] | None = None
    for console in consoles:
        tokens = _tokens(console)
        if not tokens:
            continue
        for alias in aliases:
            start = _contains(tokens, alias)
            if start is None:
                continue
            score = len(alias) * 10
            if start == 0:
                score += 3
            if start + len(alias) == len(tokens):
                score += 6
            if tokens == alias:
                score += 20
            if best is None or score > best[0]:
                best = (score, str(console))
    # A short partial match is too risky for a query filter: it could hide
    # every valid result. Fall back to path detection instead.
    if best is None or best[0] < 20:
        return ""
    return best[1]


def platform_match(game, release) -> int:
    """1 when the release names the game's platform, -1 when it names another.

    ``0`` means the release does not identify its platform, so callers keep it
    rather than guessing. The console field wins over the path because it is
    the indexer's own classification.
    """
    console = getattr(release, "platform", "") or ""
    source_path = getattr(release, "source_path", "") or ""
    detected = ""
    if console and console.casefold() != "generic":
        detected = detect_platform(console)
    if not detected:
        detected = detect_platform(source_path)
    if not detected:
        # Some trackers put the console in a tag, for example
        # ``Super Mario World (SNES)``. Only inspect bracketed tags so a game
        # whose own title mentions a console is not misclassified.
        for tag in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", getattr(release, "title", "")):
            detected = detect_platform(tag)
            if detected:
                break
    if not detected:
        return 0
    platform = getattr(game, "platform", None)
    platform_slug = getattr(platform, "slug", "")
    if platform_slug not in _catalog_slugs():
        # Tests and manually created rows may not use a catalogue slug yet;
        # resolve the platform through its display name instead.
        platform_slug = detect_platform(getattr(platform, "name", "")) or platform_slug
    if not platform_slug:
        return 0
    return 1 if detected == platform_slug else -1


__all__ = ["detect_platform", "platform_match"]
