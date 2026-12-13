"""Parsers for clrmamepro DAT files and No-Intro P/C XML."""

from __future__ import annotations

import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field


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


TAG_RE = re.compile(r"[\(\[].*?[\)\]]")


def normalize_name(value: str) -> str:
    value = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", "ignore")
        .decode()
        .casefold()
    )
    value = TAG_RE.sub(" ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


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
                mapping[normalize_name(term)] = group
    return mapping


def apply_variant_groups(entries: list[ParsedEntry], mapping: dict[str, str]) -> None:
    for entry in entries:
        group = mapping.get(normalize_name(entry.name))
        if group:
            entry.variant_group = group
