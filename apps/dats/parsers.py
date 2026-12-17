"""Parsers for clrmamepro DAT files and No-Intro P/C XML."""

from __future__ import annotations

import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from apps.games.titles import TAG_RE as TITLE_TAG_RE
from apps.games.titles import is_variant_flag


@dataclass(slots=True)
class ParsedEntry:
    name: str
    rom_name: str = ""
    size: int | None = None
    crc: str = ""
    md5: str = ""
    sha1: str = ""
    region: str = ""
    serial: str = ""
    cloneof: str = ""
    romof: str = ""
    variant_group: str = ""


@dataclass(slots=True)
class ParsedDat:
    name: str = ""
    version: str = ""
    entries: list[ParsedEntry] = field(default_factory=list)


def normalize_clone_title(value: str) -> str:
    """Normalise a title for clone-list lookup without dropping disc tags.

    Region, language and revision tags are ignored so ``(USA)`` and
    ``(Europe)`` releases share a lookup key. Media markers such as
    ``(Disc 1)`` and edition qualifiers stay in the key: stripping every
    parenthesised tag would collapse ``(Disc 1)`` and ``(Disc 2)`` onto the
    same group and make a clone list overwrite one disc with the other.
    """
    folded = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", "ignore")
        .decode()
        .casefold()
    )

    def replace(match: re.Match) -> str:
        if match.group(0).startswith("["):
            return " "
        inner = match.group(0)[1:-1]
        parts = inner.split(",")
        if parts and all(is_variant_flag(part) for part in parts):
            return " "
        return f" {inner} "

    folded = TITLE_TAG_RE.sub(replace, folded)
    folded = re.sub(r"[^a-z0-9]+", " ", folded)
    return " ".join(folded.split())


def normalize_name(value: str) -> str:
    """Backwards-compatible alias for :func:`normalize_clone_title`."""
    return normalize_clone_title(value)


def _decode(content: bytes | str) -> str:
    if isinstance(content, str):
        return content
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", "replace")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _first_text(element, names) -> str:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local_name(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def _parse_xml_source(source) -> ParsedDat:
    parsed = ParsedDat()
    root = None
    header_seen = False
    context = ET.iterparse(source, events=("start", "end"))
    try:
        for event, element in context:
            if root is None and event == "start":
                root = element
            if event != "end":
                continue
            tag = _local_name(element.tag)
            if tag == "header" and not header_seen:
                header_seen = True
                parsed.name = _first_text(
                    element, ("name", "description")
                )
                parsed.version = _first_text(element, ("version",))
                element.clear()
                continue
            if tag not in {"game", "machine"}:
                continue
            name = element.attrib.get("name") or _first_text(
                element, ("description",)
            )
            if not name:
                element.clear()
                continue
            serial = element.attrib.get("serial", "")
            base = {
                "name": name,
                "region": element.attrib.get("region", ""),
                "cloneof": element.attrib.get("cloneof", ""),
                "romof": element.attrib.get("romof", ""),
            }
            roms = [
                child
                for child in element
                if _local_name(child.tag) in {"rom", "disk"}
                and child.attrib
            ]
            if not roms:
                parsed.entries.append(ParsedEntry(**base, serial=serial))
            else:
                for rom in roms:
                    parsed.entries.append(
                        ParsedEntry(
                            **base,
                            rom_name=rom.attrib.get("name", ""),
                            size=_to_int(rom.attrib.get("size")),
                            crc=rom.attrib.get("crc", "").upper(),
                            md5=rom.attrib.get("md5", "").upper(),
                            sha1=rom.attrib.get("sha1", "").upper(),
                            serial=rom.attrib.get("serial") or serial,
                        )
                    )
            element.clear()
    finally:
        context.close()
    if not parsed.name and root is not None:
        parsed.name = root.attrib.get("name", "")
    return parsed


def _parse_xml(text: str) -> ParsedDat:
    return _parse_xml_source(io.StringIO(text))


def _to_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _find_block(text: str, start: int) -> tuple[str, int] | None:
    """Read a parenthesised block starting at ``start`` (after its ``(``)."""
    depth = 1
    quote = False
    index = start
    while index < len(text):
        char = text[index]
        if char == '"' and (index == 0 or text[index - 1] != "\\"):
            quote = not quote
        elif not quote:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    return text[start:index], index + 1
        index += 1
    return None


def _parse_attributes(block: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in re.finditer(
        r'([A-Za-z_][\w-]*)\s+(?:"([^"]*)"|([^\s"]+))', block
    ):
        key = match.group(1).lower()
        value = match.group(2) if match.group(2) is not None else match.group(3)
        attrs[key] = value
    return attrs


def _parse_game_body(body: str, parsed: ParsedDat) -> None:
    # Game-level attributes are the lines before the first nested element.
    first_rom = re.search(r"(?mi)^\s*(?:rom|disk|sample|archive)\s*\(", body)
    head = body[: first_rom.start()] if first_rom else body
    attrs = _parse_attributes(head)
    name = attrs.get("name", "")
    if not name:
        return
    serial = attrs.get("serial", "")
    base = {
        "name": name,
        "region": attrs.get("region", ""),
        "cloneof": attrs.get("cloneof", ""),
        "romof": attrs.get("romof", ""),
    }

    roms = []
    for rom_match in re.finditer(r"(?mi)^\s*(?:rom|disk)\s*\(", body):
        rom_block = _find_block(body, rom_match.end())
        if not rom_block:
            continue
        rom_attrs = _parse_attributes(rom_block[0])
        if rom_attrs:
            roms.append(rom_attrs)

    if not roms:
        parsed.entries.append(ParsedEntry(**base, serial=serial))
        return
    for rom_attrs in roms:
        parsed.entries.append(
            ParsedEntry(
                **base,
                rom_name=rom_attrs.get("name", ""),
                size=_to_int(rom_attrs.get("size")),
                crc=rom_attrs.get("crc", "").upper(),
                md5=rom_attrs.get("md5", "").upper(),
                sha1=rom_attrs.get("sha1", "").upper(),
                serial=rom_attrs.get("serial") or serial,
            )
        )


def _paren_delta(line: str) -> int:
    depth = 0
    quote = False
    for char in line:
        if char == '"':
            quote = not quote
        elif not quote:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
    return depth


def _parse_text_lines(lines) -> ParsedDat:
    parsed = ParsedDat()
    buffer: list[str] = []
    depth = 0
    block_type = ""
    for line in lines:
        if depth == 0:
            match = re.match(
                r"(?i)^\s*(clrmamepro|mame|game|machine)\s*\(",
                line,
            )
            if not match:
                continue
            block_type = match.group(1).lower()
            buffer = [line]
            depth = _paren_delta(line)
            if depth > 0:
                continue
        else:
            buffer.append(line)
            depth += _paren_delta(line)
            if depth > 0:
                continue

        block = "".join(buffer)
        start = block.find("(")
        end = block.rfind(")")
        if start >= 0 and end > start:
            body = block[start + 1 : end]
            if block_type in {"clrmamepro", "mame"}:
                attrs = _parse_attributes(body)
                parsed.name = attrs.get("name", "")
                parsed.version = attrs.get("version", "")
            else:
                _parse_game_body(body, parsed)
        buffer = []
        depth = 0
        block_type = ""
    return parsed


def _parse_text(text: str) -> ParsedDat:
    return _parse_text_lines(text.splitlines(keepends=True))


def parse_dat(content: bytes | str) -> ParsedDat:
    """Parse a DAT file, auto-detecting XML or clrmamepro text."""
    text = _decode(content)
    stripped = text.lstrip()
    if stripped.startswith("<"):
        return _parse_xml(stripped)
    return _parse_text(text)


def parse_dat_file(path) -> ParsedDat:
    """Parse a DAT from disk without loading text DATs fully into memory."""
    with open(path, "rb") as raw:
        head = raw.read(4096)
        raw.seek(0)
        if head.lstrip().startswith(b"<"):
            return _parse_xml_source(raw)
        with io.TextIOWrapper(
            raw, encoding="utf-8-sig", errors="replace"
        ) as stream:
            return _parse_text_lines(stream)


def parse_clone_list(content: bytes | str) -> dict[str, str]:
    """Map normalised game titles to their Retool variant group."""
    data = json.loads(_decode(content))
    mapping: dict[str, str] = {}
    for variant in data.get("variants", []):
        group = variant.get("group", "").strip()
        if not group:
            continue
        for title in variant.get("titles", []):
            term = (title.get("searchTerm") or title.get("name") or "").strip()
            if term:
                mapping[normalize_clone_title(term)] = group
    return mapping


def _clone_field(entry, name: str) -> str:
    if isinstance(entry, dict):
        return str(entry.get(name) or "").strip()
    return str(getattr(entry, name, "") or "").strip()


def clone_family_groups(
    entries, preferred: dict[str, str] | None = None
) -> dict[str, str]:
    """Return ``{entry name: family group}`` from DAT parent/clone links.

    A DAT's explicit ``cloneof`` relationship is authoritative for a clone
    family, including localized titles whose base names do not match. Parent
    rows are included in the returned mapping so the whole family receives the
    same variant group. ``romof`` is deliberately not used here: in arcade
    DATs it often names a BIOS shared by unrelated games, not a game variant.
    """
    items = [
        entry
        for entry in entries
        if _clone_field(entry, "name")
    ]
    if not items:
        return {}
    by_name: dict[str, object] = {}
    by_key: dict[str, object] = {}
    for entry in items:
        name = _clone_field(entry, "name")
        by_name.setdefault(name, entry)
        key = normalize_clone_title(name)
        if key:
            by_key.setdefault(key, entry)

    def find(value: str):
        entry = by_name.get(value)
        if entry is not None:
            return entry
        key = normalize_clone_title(value)
        return by_key.get(key) if key else None

    groups: dict[str, str] = {}
    for entry in items:
        target = _clone_field(entry, "cloneof")
        if not target:
            continue
        chain = [entry]
        seen = {id(entry)}
        current_target = target
        group = current_target
        while current_target:
            parent = find(current_target)
            if parent is None:
                group = current_target
                break
            if id(parent) in seen:
                group = _clone_field(chain[-1], "name")
                break
            chain.append(parent)
            seen.add(id(parent))
            parent_target = _clone_field(parent, "cloneof")
            if not parent_target:
                group = _clone_field(parent, "name")
                break
            current_target = parent_target
        if not group:
            continue
        root_name = _clone_field(chain[-1], "name")
        family = (preferred or {}).get(root_name) or _clone_field(
            chain[-1], "variant_group"
        )
        if family:
            group = family
        for member in chain:
            groups[_clone_field(member, "name")] = group
    return groups


def apply_variant_groups(entries: list[ParsedEntry], mapping: dict[str, str]) -> None:
    for entry in entries:
        group = mapping.get(normalize_clone_title(entry.name))
        if group:
            entry.variant_group = group
    # Explicit cloneof attributes in an imported P/C DAT take precedence
    # over the downloaded Retool clone list.
    explicit = clone_family_groups(entries)
    if not explicit:
        return
    by_name = {entry.name: entry for entry in entries}
    for name, group in explicit.items():
        entry = by_name.get(name)
        if entry is not None:
            entry.variant_group = group
