"""Title normalisation used to tell truly distinct DAT releases apart."""

from __future__ import annotations

import re
import unicodedata

TAG_RE = re.compile(r"[\(\[].*?[\)\]]")
_PUREDOS_NAME_RE = re.compile(
    r"^(?P<base>.+?)\s*\((?P<year>"
    r"(?:19|20)\d{2}|(?:19|20)\d[xX]|(?:19|20)[xX]{2}"
    r")\s*\)(?P<tail>.*?)\.(?:dosz|dosx|zip)$",
    re.IGNORECASE | re.DOTALL,
)


def pure_dos_parts(value: str) -> tuple[str, str] | None:
    """Split a PureDOS package name into its game title and metadata tail.

    PureDOS DAT names use the ``Title (Year) (Company) (Variant).dosz``
    convention, while Total DOS Collection DAT names use the similar
    ``Title (Year)(Publisher) [Tags].zip`` convention.  The year and
    everything after it describe the package (company, region, language,
    installation media and so on), not the game title, so catalogue titles
    and family keys are based on the leading title.
    """
    if not isinstance(value, str):
        return None
    match = _PUREDOS_NAME_RE.match(value.strip())
    if not match:
        return None
    return match.group("base").strip(), match.group("tail")


def _pure_dos_base(value: str) -> str:
    parts = pure_dos_parts(value)
    return parts[0] if parts else value


def _fold_title(value: str) -> str:
    """Fold accents and case while preserving non-Latin scripts.

    Latin diacritics are removed for stable ASCII keys, but CJK, Cyrillic,
    Hebrew and other scripts are kept so titles written only in those scripts
    never collapse to an empty key.
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(
        character
        for character in text
        if not unicodedata.combining(character)
    )
    return text.casefold()


def _normalize_words(value: str) -> str:
    folded = _fold_title(value)
    normalized = re.sub(r"[^a-z0-9]+", " ", folded)
    if not normalized.strip():
        normalized = re.sub(
            r"[^\w]+", " ", folded, flags=re.UNICODE
        ).replace("_", " ")
    return " ".join(normalized.split())


_PART_TAG_RE = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
_PART_TAG_WORDS = {"of", "side", "part", "disc", "disk", "cd", "tape"}
_ROMAN_RE = re.compile(r"^(?:i|ii|iii|iv|v|vi|vii|viii|ix|x)$")
_PART_WORD_RE = re.compile(
    r"\b(?:disc|disk|cd|side|tape|part)\b", re.IGNORECASE
)
_PART_KEYWORDS = r"(?:disc|disk|cd|side|part|tape)"
_PART_VALUE = r"(?:[a-z]?\d+|\d*[a-z](?:/[a-z])*|ii|iii|iv|vi|vii|viii|ix)"
_PART_SPEC = (
    rf"{_PART_KEYWORDS}\s+{_PART_VALUE}"
    r"(?:\s+of\s+\d+)?(?:\s+side\s+[a-z0-9]+)?"
)
_PLAIN_PART_RE = re.compile(
    rf"(?i)(?:^|[\s]*[-–—_]+[\s]*){_PART_SPEC}(?=$|[\s\-–—_\(\[])"
)
_PART_KEYWORDS_SET = {"disc", "disk", "cd", "side", "part", "tape"}


def _is_part_token(token: str) -> bool:
    if token in _PART_TAG_WORDS or token.isdigit():
        return True
    if len(token) == 1 and token.isalpha():
        return True
    return bool(_ROMAN_RE.match(token))


def _normalize_part_phrase(value: str) -> str:
    lowered = value.casefold().strip()
    # ``Disc-B`` / ``Disk-1`` are hyphenated part values; ``CD-i`` is a
    # platform format, so ``cd`` is deliberately not split on the hyphen.
    lowered = re.sub(
        r"(?i)\b(disc|disk|side|part|tape)[-_]+(?=[a-z0-9])",
        r"\1 ",
        lowered,
    )
    lowered = re.sub(
        r"(?i)\b(disc|disk|cd|side|part|tape)(?=\d)",
        r"\1 ",
        lowered,
    )
    return lowered


def _part_phrase_marker(value: str) -> str:
    """Parse a phrase that starts with a part keyword and return its marker."""
    tokens = [token for token in re.split(r"[\s,/]+", value) if token]
    if not tokens or tokens[0] not in _PART_KEYWORDS_SET:
        return ""
    keyword = tokens[0]
    rest = [token for token in tokens[1:] if token != "-"]
    if not rest:
        if keyword in {"disc", "disk"}:
            return "disc"
        if keyword == "cd":
            return ""
        return keyword
    for token in rest:
        if not _is_part_token(token):
            return ""
    normalized = ["disc" if token in {"disk", "cd"} else token for token in rest]
    if keyword in {"disk", "cd"}:
        keyword = "disc"
    return re.sub(r"[^a-z0-9]+", "", keyword + "".join(normalized))


def _part_marker_inner(inner: str) -> str:
    raw = inner.strip()
    if not raw:
        return ""
    lowered = _normalize_part_phrase(raw)
    marker = _part_phrase_marker(lowered)
    if marker:
        return marker
    # Content labels can contain a part word in the middle, for example
    # ``(Bonus Disc Part 1/2)``. Bare trailing label words such as
    # ``(Evolution Disc)`` or ``(Arcade Disc)`` are not part identities.
    for match in re.finditer(
        r"\b(?:disc|disk|cd|side|part|tape)\b", lowered
    ):
        candidate = lowered[match.start() :].strip()
        if match.start() > 0 and candidate == match.group(0):
            continue
        marker = _part_phrase_marker(candidate)
        if marker:
            return marker
    return ""


def release_part_marker(value: str) -> str:
    """Return a stable marker for a disc/side/part suffix or tag.

    Handles both parenthesised tags (``(Side A)``, ``(Tape 1 of 2 Side B)``)
    and plain TOSEC-style suffixes (``Game - Side A``). ``Disk`` and ``Disc``
    spellings share one canonical marker and multiple tags are sorted so
    equivalent compound markers compare equal. Titles such as ``Side Arms``
    are not mistaken for part markers.
    """
    value = _pure_dos_base(value or "")
    markers = set()
    for match in _PART_TAG_RE.finditer(value):
        marker = _part_marker_inner(match.group(1))
        if marker:
            markers.add(marker)
    if markers:
        return "-".join(sorted(markers))
    match = _PLAIN_PART_RE.search(value or "")
    if match:
        phrase = _normalize_part_phrase(match.group(0))
        tokens = re.findall(r"[a-z0-9]+", phrase)
        if tokens:
            tokens = ["disc" if token == "disk" else token for token in tokens]
            marker = "".join(tokens)
            return "disc" if marker == "disk" else marker
    return ""


def release_part_sort_key(value: str) -> tuple:
    """Sort part markers numerically first, then alphabetically."""
    marker = release_part_marker(value)
    if not marker:
        return (2, "")
    digits = re.search(r"\d+", marker)
    if digits:
        return (0, int(digits.group(0)), marker)
    return (1, marker)


def _strip_plain_part_tags(value: str) -> str:
    cleaned = _PLAIN_PART_RE.sub(" ", value)
    if cleaned != value and not re.search(r"[A-Za-z0-9]", cleaned):
        return value
    return cleaned


def normalize_exact_title(value: str) -> str:
    """Case/punctuation-insensitive key that keeps tags and part markers."""
    return _normalize_words(_pure_dos_base(value))


def game_sort_title(title: str) -> str:
    """Sortable game title that ignores a leading article."""
    sort_title = (title or "").lower().strip()
    for article in ("the ", "a ", "an "):
        if sort_title.startswith(article):
            return sort_title[len(article) :]
    return sort_title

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
    "czech republic",
    "czechoslovakia",
    "slovakia",
    "hungary",
    "ukraine",
    "belarus",
    "romania",
    "croatia",
    "slovenia",
    "serbia",
    "bulgaria",
    "greece",
    "turkey",
    "iran",
    "israel",
    "india",
    "indonesia",
    "malaysia",
    "singapore",
    "south africa",
    "united kingdom",
    "great britain",
    "england",
    "scotland",
    "wales",
    "ireland",
    "iceland",
    "estonia",
    "latvia",
    "lithuania",
    "moldova",
    "georgia",
    "armenia",
    "azerbaijan",
    "kazakhstan",
    "uzbekistan",
    "yugoslavia",
    "soviet union",
    "austria",
    "bosnia and herzegovina",
    "switzerland",
    "hong kong",
    "peru",
    "belgium",
    "uruguay",
    "greenland",
    "uk",
    "eu",
    "at",
    "be",
    "ch",
    "cz",
    "gl",
    "lt",
    "md",
    "pe",
    "rs",
    "sk",
    "uy",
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
    "sr",
    "hr",
    "bs",
    "mk",
    "sq",
    "bg",
    "el",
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


# TOSEC uses parenthesised tags to separate dumps by hardware or media
# format: ``(+3)``, ``(48K)``, ``(128K)``, ``(Side A)``, ``(Tape 1 of 2)``,
# ``(Disk 2)`` or ``(Part 1 of 3)``.  They describe the same game, so the
# catalogue groups them as one entry and any format can match it.
_TECHNICAL_TAG_RE = re.compile(
    r"^(?:"
    r"\+[23](?:a)?(?:-\+[23](?:a)?)?|"
    r"(?:16|48|128)k(?:[-/](?:16|48|128)k)?|"
    r"(?:side|disk|disc|tape|part|level|stage|cassette|cartridge|snapshot)\b.*|"
    r"cd\s+[a-z0-9]+.*|"
    r"tc20(?:48|68)-ts2068|"
    r"timex\s+tx2068|"
    r"(?:pentagon|scorpion|atm|m[36])(?:\s+\d+k)?|"
    r"sam\s+coupe|"
    r"zx-uno|zx-evolution|"
    r"jupiter\s+ace|lambda\s+8300|"
    r"next(?:\s+\d+k)?"
    r")$"
)


def is_part_tag(value: str) -> bool:
    """Whether a tag describes a media part (disc, side, tape…)."""
    part = value.strip().casefold()
    return bool(part) and bool(_PART_WORD_RE.search(part))


def is_technical_tag(value: str) -> bool:
    """Whether a tag describes a dump format or media split, not a release."""
    part = value.strip().casefold()
    if not part:
        return False
    if _TECHNICAL_TAG_RE.match(part):
        return True
    # Content labels attached to discs such as ``(Evolution Disc)`` or
    # ``(Bonus Disc)`` describe a part of the release, not a different game.
    return is_part_tag(part)


def _strip_tag(match: re.Match, predicate) -> str:
    """Remove a tag when it is a flag, a technical marker or in brackets.

    Square brackets are TOSEC dump markers (``[a]``, ``[h Hack]``,
    ``[tr ru]``, ``[m tzxtools]``…).  They do not identify a different game.
    """
    if match.group(0).startswith("["):
        return " "
    inner = match.group(0)[1:-1]
    parts = inner.split(",")
    if parts and all(
        predicate(part) or is_technical_tag(part) for part in parts
    ):
        return " "
    # Keep unknown qualifiers: they identify a distinct release, such as
    # "(Namco)" versus "(Tengen)".
    return f" {inner} "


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
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", part))


def _strip_flag_tags(match: re.Match) -> str:
    return _strip_tag(match, is_flag_tag)


def normalize_dat_title(value: str) -> str:
    """Normalize a title for grouping and DAT-to-catalogue matching.

    Region, language, revision and dump flags are ignored so a ``(Rev 1)`` or
    ``(Europe)`` ROM still belongs to its catalogue game. Unknown qualifiers
    are kept because they can identify a genuinely different release, such as
    the Namco and Tengen versions of Ms. Pac-Man.
    """
    value = _strip_plain_part_tags(_fold_title(_pure_dos_base(value)))
    value = TAG_RE.sub(_strip_flag_tags, value)
    return _normalize_words(value)


def normalize_clone_title(value: str) -> str:
    """Normalise a title for clone-list lookup with canonical part markers.

    Region, language and revision tags are ignored so ``(USA)`` and
    ``(Europe)`` releases share a lookup key. Media/part markers such as
    ``(Disc 1)``, ``(Disk 1)``, ``(Side A)`` or ``- Side A`` stay in the key
    in canonical form (spelling and tag order do not matter), so a clone list
    matches the right disc/side without merging different parts. Content
    labels such as ``(Evolution Disc)`` are technical tags and are ignored.
    """
    folded = _fold_title(_pure_dos_base(value))
    markers: list[str] = []

    def replace(match: re.Match) -> str:
        if match.group(0).startswith("["):
            return " "
        inner = match.group(0)[1:-1]
        part_marker = _part_marker_inner(inner)
        if part_marker:
            markers.append(re.sub(r"of\d+", "", part_marker))
            return " "
        parts = inner.split(",")
        if parts and all(
            is_variant_flag(part) or is_technical_tag(part)
            for part in parts
        ):
            return " "
        return f" {inner} "

    folded = TAG_RE.sub(replace, folded)
    plain = _PLAIN_PART_RE.search(folded)
    if plain:
        phrase = _normalize_part_phrase(plain.group(0))
        tokens = re.findall(r"[a-z0-9]+", phrase)
        if tokens:
            tokens = [
                "disc" if token == "disk" else token for token in tokens
            ]
            marker = "".join(tokens)
            markers.append(re.sub(r"of\d+", "", marker))
            folded = (
                folded[: plain.start()] + " " + folded[plain.end() :]
            )
    if markers:
        folded = f"{folded} {' '.join(sorted(set(markers)))} "
    return _normalize_words(folded)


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
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", part))


def _strip_variant_tags(match: re.Match) -> str:
    return _strip_tag(match, is_variant_flag)


def is_region_language_tag(value: str) -> bool:
    part = value.strip().casefold()
    return bool(part) and (part in _REGION_FLAGS or part in _LANGUAGE_FLAGS)


def _strip_region_language_tags(match: re.Match) -> str:
    return _strip_tag(match, is_region_language_tag)


def normalize_loose_title(value: str) -> str:
    """Loose title key: strip every tag, keeping only the base words."""
    value = _strip_plain_part_tags(_fold_title(_pure_dos_base(value)))
    value = TAG_RE.sub(" ", value)
    return _normalize_words(value)


def normalize_regional_title(value: str) -> str:
    """Title key for 1G1R regional grouping.

    Region and language tags are removed; revisions, publisher tags and
    edition qualifiers are kept so the separate version filter can decide
    which build of the selected region to keep.
    """
    value = _strip_plain_part_tags(_fold_title(_pure_dos_base(value)))
    value = TAG_RE.sub(_strip_region_language_tags, value)
    return _normalize_words(value)


def normalize_variant_title(value: str) -> str:
    """Normalize a title for 1G1R regional-variant grouping.

    Only region, language and revision tags are removed. Publisher, edition
    and dump qualifiers are kept, so ``(USA)`` and ``(Europe)`` of the same
    release collapse together while ``(Retro-Bit Generations)`` or
    ``(Namco)`` versus ``(Tengen)`` stay separate.
    """
    value = _strip_plain_part_tags(_fold_title(_pure_dos_base(value)))
    value = TAG_RE.sub(_strip_variant_tags, value)
    return _normalize_words(value)


_VERSION_FLAGS = {
    "proto",
    "prototype",
    "beta",
    "alpha",
    "demo",
    "sample",
    "preview",
    "alt",
    "fixed",
    "hack",
    "kiosk",
}
_VERSION_RE = re.compile(
    r"^(?:rev|revision|version|proto|prototype|beta|alpha|demo|sample|preview"
    r"|alt|fixed|hack|kiosk)\b"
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
    if re.search(r"\bversion\b", part):
        return True
    if re.match(r"^v\d+[a-z0-9.]*$", part):
        return True
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", part))


def is_build_tag(value: str) -> bool:
    """Whether a tag only separates builds of one game.

    Besides revisions and prototypes this covers hardware/media markers such
    as ``(+3)``, ``(128K)`` or ``(Tape 2 of 3)``, which TOSEC uses to list the
    same game several times.
    """
    return is_version_tag(value) or is_technical_tag(value)


def is_release_tag(value: str) -> bool:
    """Whether a tag does not identify a different game.

    Regions, languages, revisions, prototypes and dump formats are all
    versions of one title. Edition qualifiers such as ``(Namco)`` or
    ``(Retro-Bit Generations)`` are deliberately left out so they keep their
    own catalogue entry.
    """
    return is_variant_flag(value) or is_build_tag(value)


def _strip_build_tags(match: re.Match) -> str:
    return _strip_tag(match, is_build_tag)


def _strip_release_tags(match: re.Match) -> str:
    return _strip_tag(match, is_release_tag)


def normalize_build_title(value: str) -> str:
    """Group key that ignores builds but keeps regional releases apart.

    Used when version grouping is active but regional grouping is disabled, so
    a European prototype never merges with the American retail release.
    """
    value = _strip_plain_part_tags(_fold_title(_pure_dos_base(value)))
    return _normalize_words(TAG_RE.sub(_strip_build_tags, value))


def normalize_release_title(value: str) -> str:
    """Group key for every version of a game: one entry per base title.

    Region, language, revision, prototype and dump-format tags are removed;
    edition qualifiers remain, so ``Ms. Pac-Man (Namco)`` and
    ``Ms. Pac-Man (Tengen)`` stay separate.
    """
    value = _strip_plain_part_tags(_fold_title(_pure_dos_base(value)))
    return _normalize_words(TAG_RE.sub(_strip_release_tags, value))


_DISPLAY_SKIP_RE = re.compile(r"[\(\[].*?[\)\]]")


def clean_title(value: str, *, keep_region: bool = False) -> str:
    """Readable title with the version, dump and (optionally) region tags gone.

    ``Bubble Bobble (128K)[h Hack]`` becomes ``Bubble Bobble``; edition
    qualifiers such as ``(Namco)`` are preserved. When regional variants are
    kept as separate games, pass ``keep_region=True`` so the display title
    still distinguishes them.
    """

    puredos = pure_dos_parts(value)
    if puredos is not None:
        base, tail = puredos
        if keep_region:
            labels = []
            for match in TAG_RE.finditer(tail):
                for part in match.group(0)[1:-1].split(","):
                    label = part.strip()
                    if not label or label in labels:
                        continue
                    flag = label.casefold()
                    if flag in _REGION_FLAGS or flag in _LANGUAGE_FLAGS:
                        labels.append(label)
            if labels:
                base = f"{base} " + " ".join(
                    f"({label})" for label in labels
                )
        value = base

    def replace(match: re.Match) -> str:
        if match.group(0).startswith("["):
            return " "
        inner = match.group(0)[1:-1]
        parts = inner.split(",")
        removable = all(
            is_build_tag(part)
            or (not keep_region and is_region_language_tag(part))
            for part in parts
        )
        return " " if removable else f" {match.group(0)} "

    cleaned = _DISPLAY_SKIP_RE.sub(replace, _strip_plain_part_tags(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    return cleaned or value.strip()


def version_group_key(title: str) -> str:
    """Group key for builds of one regional release (version filter)."""
    return normalize_build_title(title) or title.casefold()


def clean_variant_group(variant_group: str) -> str:
    """Human-readable clone family with part markers removed.

    ``Final Fantasy VII (Disc 1)`` and ``Rival Schools ... (Disc 2)
    (Evolution Disc)`` become their base family name so every disc/side of
    one logical release shares a single stored ``variant_group``.
    """
    if not variant_group:
        return ""
    cleaned = clean_title(variant_group)
    return cleaned or variant_group.strip()


def release_group_key(variant_group: str, title: str) -> str:
    """Group key used to store one catalogue game per logical release.

    A Retool clone list names the family, so it wins; part markers in that
    group are removed so every disc/side/tapes belongs to the same family.
    Otherwise the release title is normalised (region, revision and media
    tags removed, edition qualifiers kept).
    """
    if variant_group:
        normalized = normalize_release_title(variant_group)
        if normalized:
            return normalized
    normalized = normalize_release_title(title)
    if normalized:
        return normalized
    return (variant_group or title).casefold()


_KIND_PATTERNS = (
    (re.compile(r"^(?:rev(?:ision)?|version|ver)\b", re.IGNORECASE), 1),
    (
        re.compile(
            r"^(?:proto(?:type)?|beta|alpha|demo|sample|preview)\b",
            re.IGNORECASE,
        ),
        2,
    ),
    (re.compile(r"^(?:alt|fixed|hack|kiosk)\b", re.IGNORECASE), 3),
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)*")

# TOSEC dump flags: ``[!]`` is verified, ``[a]`` an alternate dump; ``[b]``,
# ``[o]``, ``[u]`` and ``[p]`` are damaged or pirated. Hacks, trainers and
# translations are worse representatives than a clean retail dump.
_DUMP_PENALTIES = {
    "!": -8,
    "a": 1,
    "f": 2,
    "t": 4,
    "cr": 5,
    "h": 8,
    "m": 8,
    "tr": 8,
    "b": 20,
    "o": 20,
    "u": 20,
    "p": 20,
}


def _tag_numbers(text: str) -> tuple[int, ...]:
    return tuple(
        int(part)
        for number in _NUMBER_RE.findall(text)
        for part in number.split(".")
    )


def _build_info(title: str) -> tuple[int, tuple[int, ...]]:
    """The kind and version number selected by a title's build tags."""
    tags = [match.group(0)[1:-1] for match in TAG_RE.finditer(title)]
    kind = 0
    numbers: tuple[int, ...] = ()
    for tag in tags:
        for part in tag.split(","):
            part_kind, part_numbers = _version_info(part)
            if part_kind > kind or (
                part_kind == kind and part_numbers > numbers
            ):
                kind = part_kind
                if part_numbers:
                    numbers = part_numbers
    return kind, numbers


def version_build_info(title: str) -> tuple[int, tuple[int, ...]]:
    """Build kind and version numbers, ignoring dump quality."""
    return _build_info(title)


def version_build_key(title: str) -> tuple[int, tuple[int, ...]]:
    """Sortable build identity where higher revisions rank first."""
    kind, numbers = _build_info(title)
    return kind, tuple(-number for number in numbers)


def format_signature(title: str) -> tuple[str, ...]:
    """Sorted technical format tags that identify one release variant.

    Dump flags (``[!]``, ``[h Hack]``) and part markers are excluded: dumps
    compete inside a part selection while formats (``(+3)``, ``(128K)``)
    identify separate releases of the same game.
    """
    tags = set()
    for match in TAG_RE.finditer(title or ""):
        if match.group(0).startswith("["):
            continue
        inner = match.group(0)[1:-1].strip()
        parts = [part.strip() for part in inner.split(",") if part.strip()]
        if not parts:
            continue
        if all(
            is_technical_tag(part)
            and not is_part_tag(part)
            and not is_version_tag(part)
            for part in parts
        ):
            tags.add(inner.casefold())
    return tuple(sorted(tags))


def _version_info(tag: str) -> tuple[int, tuple[int, ...]]:
    """The build kind and number a single tag describes.

    Kind 0 is a final release, 1 a revision/version, 2 a prototype/beta/demo
    and 3 an alternate/hacked build. Numbers are read only from the tag that
    names a version, so a release year elsewhere cannot outrank ``Rev 3``.
    """
    part = tag.strip()
    if not part:
        return 0, ()
    lowered = part.casefold()
    for pattern, kind in _KIND_PATTERNS:
        if pattern.match(lowered):
            return kind, _tag_numbers(part)
    version = re.match(r"^v\s*([\d.]+)", lowered)
    if version:
        return 1, _tag_numbers(version.group(1))
    version_word = re.search(r"\bversion\b(.*)", lowered)
    if version_word:
        return 1, _tag_numbers(version_word.group(1))
    if re.match(r"^\d+(?:\.\d+)+$", lowered):
        return 1, _tag_numbers(lowered)
    return 0, ()


def _dump_penalty(title: str) -> int:
    penalty = 0
    for match in re.finditer(r"\[(.*?)\]", title):
        for raw in match.group(1).split(","):
            flag = raw.strip().casefold()
            if not flag:
                continue
            key = flag[0]
            if flag[:2] in _DUMP_PENALTIES:
                key = flag[:2]
            penalty += _DUMP_PENALTIES.get(key, 6)
    return penalty


def version_rank(title: str) -> tuple[int, tuple[int, ...], int, str]:
    """Preference order inside a version group (lower is better).

    A final release beats a revision, a revision beats a prototype and a
    prototype beats an alternate/hacked build. Inside one kind the highest
    version wins, so ``v1.10`` beats ``v1.9``, ``Rev 3`` beats ``Rev 1`` and
    ``Proto 3`` beats ``Proto 1``. Clean dumps beat damaged or modified ones.
    """
    kind, numbers = _build_info(title)
    # The kind and dump quality decide first, so a clean retail release beats
    # a hacked or translated build even when that build is tagged for a more
    # preferred region. The caller adds the region rank next.
    return (
        kind,
        _dump_penalty(title),
        tuple(-number for number in numbers),
        title.casefold(),
    )


def variant_group_key(variant_group: str, title: str) -> str:
    """Group key used by 1G1R for regional variants of the same release.

    Retool's group already represents a known clone family, so it is used as
    is (minus part markers). Entries outside a clone list still group regional
    revisions by their title, while edition qualifiers such as
    ``(Retro-Bit Generations)`` keep the release separate.
    """
    if variant_group:
        normalized = normalize_variant_title(variant_group)
        if normalized:
            return normalized
    regional = normalize_regional_title(title)
    if regional:
        return regional
    return (variant_group or title).casefold()


__all__ = [
    "TAG_RE",
    "clean_title",
    "clean_variant_group",
    "format_signature",
    "game_sort_title",
    "is_build_tag",
    "is_flag_tag",
    "is_part_tag",
    "is_region_language_tag",
    "is_release_tag",
    "is_technical_tag",
    "is_variant_flag",
    "is_version_tag",
    "normalize_build_title",
    "normalize_clone_title",
    "normalize_dat_title",
    "normalize_exact_title",
    "normalize_loose_title",
    "normalize_regional_title",
    "normalize_release_title",
    "normalize_variant_title",
    "release_group_key",
    "release_part_marker",
    "release_part_sort_key",
    "variant_group_key",
    "version_build_info",
    "version_build_key",
    "version_group_key",
    "version_rank",
]
