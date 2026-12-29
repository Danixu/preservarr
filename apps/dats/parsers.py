"""Parsers for clrmamepro DAT files and No-Intro P/C XML."""

from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from apps.games.titles import normalize_clone_title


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
    description: str = ""
    merge: str = ""
    optional: bool = False
    status: str = ""
    is_disk: bool = False
    rom_region: str = ""


@dataclass(slots=True)
class ParsedMachine:
    """Machine-level metadata from MAME ListXML or clrmamepro DATs."""

    name: str
    description: str = ""
    year: str = ""
    manufacturer: str = ""
    cloneof: str = ""
    romof: str = ""
    sampleof: str = ""
    is_bios: bool = False
    is_device: bool = False
    runnable: bool = True
    device_refs: list[str] = field(default_factory=list)
    samples: list[str] = field(default_factory=list)
    sourcefile: str = ""


@dataclass(slots=True)
class ParsedDat:
    name: str = ""
    version: str = ""
    entries: list[ParsedEntry] = field(default_factory=list)
    machines: list[ParsedMachine] = field(default_factory=list)
    is_mame: bool = False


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


def _to_bool(value, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    normalized = str(value).strip().casefold()
    if normalized in {"1", "true", "yes", "y"}:
        return True
    if normalized in {"0", "false", "no", "n"}:
        return False
    return default


def _first_text(element, names) -> str:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local_name(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def _parse_xml_machine(element, parsed: ParsedDat) -> None:
    attrs = element.attrib
    description = _first_text(element, ("description",))
    name = attrs.get("name") or description
    if not name:
        return
    machine = ParsedMachine(
        name=name,
        description=description,
        year=_first_text(element, ("year",)),
        manufacturer=_first_text(element, ("manufacturer",)),
        cloneof=attrs.get("cloneof", ""),
        romof=attrs.get("romof", ""),
        sampleof=attrs.get("sampleof", ""),
        is_bios=_to_bool(attrs.get("isbios"), False),
        is_device=_to_bool(attrs.get("isdevice"), False),
        runnable=_to_bool(attrs.get("runnable"), True),
        device_refs=[
            child.attrib["name"]
            for child in element
            if _local_name(child.tag) == "device_ref"
            and child.attrib.get("name")
        ],
        samples=[
            child.attrib["name"]
            for child in element
            if _local_name(child.tag) == "sample"
            and child.attrib.get("name")
        ],
        sourcefile=attrs.get("sourcefile", ""),
    )
    parsed.machines.append(machine)
    serial = attrs.get("serial", "")
    base = {
        "name": name,
        "region": attrs.get("region", ""),
        "cloneof": machine.cloneof,
        "romof": machine.romof,
        "description": machine.description,
    }
    files = [
        child
        for child in element
        if _local_name(child.tag) in {"rom", "disk"} and child.attrib
    ]
    if not files:
        parsed.entries.append(ParsedEntry(**base, serial=serial))
        return
    for child in files:
        is_disk = _local_name(child.tag) == "disk"
        file_attrs = child.attrib
        parsed.entries.append(
            ParsedEntry(
                **base,
                rom_name=file_attrs.get("name", ""),
                size=_to_int(file_attrs.get("size")),
                crc=file_attrs.get("crc", "").upper(),
                md5=file_attrs.get("md5", "").upper(),
                sha1=file_attrs.get("sha1", "").upper(),
                serial=file_attrs.get("serial") or serial,
                merge=file_attrs.get("merge", "").strip(),
                optional=_to_bool(file_attrs.get("optional"), False),
                status=file_attrs.get("status", "").strip(),
                is_disk=is_disk,
                rom_region=file_attrs.get("region", "").strip(),
            )
        )


_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


def _sanitize_xml_entities(text: str, *, final: bool = False) -> tuple[str, str]:
    """Escape bare ampersands so leniently-exported DATs remain well-formed.

    Some upstream catalogues (for example PureDOS) put raw ``&`` characters
    in links or descriptions instead of ``&amp;``.  Streaming parsers stop at
    the first such token, so escape only invalid entities while preserving
    real XML/numeric entities.  A trailing partial entity is returned as
    pending data until the next chunk (or the end of the stream).
    """
    parts: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        amp = text.find("&", index)
        if amp < 0:
            parts.append(text[index:])
            break
        parts.append(text[index:amp])
        cursor = amp + 1
        numeric = cursor < length and text[cursor] == "#"
        if numeric:
            cursor += 1
            if cursor < length and text[cursor] in "xX":
                cursor += 1
                start = cursor
                while cursor < length and text[cursor] in "0123456789abcdefABCDEF":
                    cursor += 1
                valid_body = cursor > start
            else:
                start = cursor
                while cursor < length and text[cursor].isdigit():
                    cursor += 1
                valid_body = cursor > start
            entity_name = ""
        else:
            start = cursor
            while cursor < length and (
                text[cursor].isalnum() or text[cursor] in "._:-"
            ):
                cursor += 1
            entity_name = text[start:cursor]
            valid_body = bool(entity_name) and entity_name[0].isalpha()

        if cursor == length and not final:
            # Could still become a complete entity in the next chunk.
            return "".join(parts), text[amp:]
        if valid_body and cursor < length and text[cursor] == ";":
            if numeric or entity_name in _XML_ENTITIES:
                parts.append(text[amp : cursor + 1])
                index = cursor + 1
                continue
        parts.append("&amp;")
        index = amp + 1
    return "".join(parts), ""


class _XmlSanitizingReader:
    """File-like wrapper that fixes invalid entities as XML is streamed."""

    def __init__(self, stream):
        self._stream = stream
        self._pending = ""
        self._is_bytes: bool | None = None

    def read(self, size: int = -1):
        data = (
            self._stream.read()
            if size is None or size < 0
            else self._stream.read(size)
        )
        if self._is_bytes is None and data:
            self._is_bytes = isinstance(data, bytes)
        if isinstance(data, bytes):
            is_bytes = True
            chunk = data.decode("latin-1")
        else:
            is_bytes = False
            chunk = data or ""
        if not chunk and not self._pending:
            return data
        clean, self._pending = _sanitize_xml_entities(
            self._pending + chunk, final=not chunk
        )
        if is_bytes or self._is_bytes:
            return clean.encode("latin-1")
        return clean


def _parse_xml_source(source) -> ParsedDat:
    parsed = ParsedDat()
    root = None
    header_seen = False
    context = ET.iterparse(
        _XmlSanitizingReader(source), events=("start", "end")
    )
    try:
        for event, element in context:
            if root is None and event == "start":
                root = element
                root_tag = _local_name(root.tag)
                if root_tag == "mame":
                    parsed.is_mame = True
                    build = root.attrib.get("build", "").strip()
                    if build:
                        parsed.version = build
                        parsed.name = parsed.name or "MAME"
            if event != "end":
                continue
            tag = _local_name(element.tag)
            if tag == "header" and not header_seen:
                header_seen = True
                parsed.name = _first_text(
                    element, ("name", "description")
                )
                parsed.version = _first_text(element, ("version",))
                if parsed.name.strip().casefold() == "mame":
                    parsed.is_mame = True
                element.clear()
                continue
            if tag not in {"game", "machine"}:
                continue
            if tag == "machine":
                # MAME-style DATs packaged as Logiqx XML (<datafile>) use
                # <machine> elements even though the root is not <mame>.
                parsed.is_mame = True
            _parse_xml_machine(element, parsed)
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


def _quote_toggles(text: str, index: int, quote: bool) -> bool:
    """Whether a double quote starts or closes a quoted value.

    Some DOSCenter/Total DOS Collection file names contain a literal quote
    inside an unquoted value (for example ``name # L"sung.txt``).  Only a
    quote at a token boundary starts a quoted value; otherwise it is data.
    """
    if text[index] != '"':
        return False
    if index > 0 and text[index - 1] == "\\":
        return False
    if quote:
        return True
    if index == 0:
        return True
    return text[index - 1].isspace() or text[index - 1] in "(=:"


def _find_block(text: str, start: int) -> tuple[str, int] | None:
    """Read a parenthesised block starting at ``start`` (after its ``(``)."""
    depth = 1
    quote = False
    index = start
    while index < len(text):
        char = text[index]
        if char == '"' and _quote_toggles(text, index, quote):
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


def _parse_doscenter_file_attributes(block: str) -> dict[str, str]:
    """Parse a DOSCenter ``file (...)`` block.

    TDC writes file names unquoted, including spaces and punctuation, and
    places ``size``, ``date`` and ``crc`` after the name.  Split from the
    trailing known fields so ``name SoftICE 2.8 Guide.pdf size ...`` keeps
    the complete file name.
    """
    trailing = re.match(
        r"(?is)^\s*name\s+(?P<name>.*)\s+"
        r"size\s+(?P<size>\d+)\s+"
        r"date\s+\S+(?:\s+\S+)?\s+"
        r"crc\s+(?P<crc>[0-9A-Fa-f]{1,8})"
        r"(?P<tail>.*?)\s*$",
        block,
    )
    if not trailing:
        return _parse_attributes(block)
    attrs = {
        "name": trailing.group("name").strip(),
        "size": trailing.group("size"),
        "crc": trailing.group("crc"),
    }
    tail = trailing.group("tail").strip()
    if tail:
        attrs.update(_parse_attributes(tail))
    return attrs


def _parse_game_body(
    body: str, parsed: ParsedDat, *, doscenter: bool = False
) -> None:
    # Game-level attributes are the lines before the first nested element.
    first_rom = re.search(
        r"(?mi)^\s*(?:device_ref|rom|disk|file|sample|archive)\s*\(", body
    )
    head = body[: first_rom.start()] if first_rom else body
    attrs = _parse_attributes(head)
    name = attrs.get("name", "")
    if not name:
        return
    serial = attrs.get("serial", "")
    description = attrs.get("description", "")
    machine = ParsedMachine(
        name=name,
        description=description,
        year=attrs.get("year", ""),
        manufacturer=attrs.get("manufacturer", ""),
        cloneof=attrs.get("cloneof", ""),
        romof=attrs.get("romof", ""),
        sampleof=attrs.get("sampleof", ""),
        is_bios=_to_bool(attrs.get("isbios"), False),
        is_device=_to_bool(attrs.get("isdevice"), False),
        runnable=_to_bool(attrs.get("runnable"), True),
        samples=[],
        sourcefile=attrs.get("sourcefile", ""),
    )
    for match in re.finditer(r"(?mi)^\s*device_ref\s*\(", body):
        block = _find_block(body, match.end())
        if not block:
            continue
        ref_attrs = _parse_attributes(block[0])
        ref_name = ref_attrs.get("name", "")
        if not ref_name:
            values = list(ref_attrs.values())
            ref_name = values[0] if values else ""
        if ref_name and ref_name not in machine.device_refs:
            machine.device_refs.append(ref_name)
    for sample_match in re.finditer(r"(?mi)^\s*sample\s*\(", body):
        block = _find_block(body, sample_match.end())
        if not block:
            continue
        sample_attrs = _parse_attributes(block[0])
        sample_name = sample_attrs.get("name", "")
        if not sample_name:
            values = list(sample_attrs.values())
            sample_name = values[0] if values else ""
        if sample_name and sample_name not in machine.samples:
            machine.samples.append(sample_name)
    parsed.machines.append(machine)
    base = {
        "name": name,
        "region": attrs.get("region", ""),
        "cloneof": machine.cloneof,
        "romof": machine.romof,
        "description": description,
    }

    roms: list[tuple[bool, dict[str, str]]] = []
    for rom_match in re.finditer(r"(?mi)^\s*(rom|disk|file)\s*\(", body):
        tag = rom_match.group(1).casefold()
        if doscenter and tag == "file":
            # DOSCenter file blocks are single-line records whose unquoted
            # names may contain unbalanced parentheses such as
            # ``name (QUEEND1.DAT size ... )``.  Use the line's final ``)``
            # instead of parenthesis nesting for this record.
            line_end = body.find("\n", rom_match.end())
            if line_end < 0:
                line_end = len(body)
            segment = body[rom_match.end() : line_end]
            close = segment.rfind(")")
            if close < 0:
                continue
            rom_block = (segment[:close], 0)
        else:
            rom_block = _find_block(body, rom_match.end())
            if not rom_block:
                continue
        if doscenter and tag == "file":
            rom_attrs = _parse_doscenter_file_attributes(rom_block[0])
        else:
            rom_attrs = _parse_attributes(rom_block[0])
        if rom_attrs:
            roms.append((tag == "disk", rom_attrs))

    if not roms:
        parsed.entries.append(ParsedEntry(**base, serial=serial))
        return
    for is_disk, rom_attrs in roms:
        parsed.entries.append(
            ParsedEntry(
                **base,
                rom_name=rom_attrs.get("name", ""),
                size=_to_int(rom_attrs.get("size")),
                crc=rom_attrs.get("crc", "").upper(),
                md5=rom_attrs.get("md5", "").upper(),
                sha1=rom_attrs.get("sha1", "").upper(),
                serial=rom_attrs.get("serial") or serial,
                merge=rom_attrs.get("merge", "").strip(),
                optional=_to_bool(rom_attrs.get("optional"), False),
                status=rom_attrs.get("status", "").strip(),
                is_disk=is_disk,
                rom_region=rom_attrs.get("region", "").strip(),
            )
        )


def _paren_delta(line: str) -> int:
    depth = 0
    quote = False
    for index, char in enumerate(line):
        if char == '"' and _quote_toggles(line, index, quote):
            quote = not quote
        elif not quote:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
    return depth


def _parse_doscenter_header(body: str, parsed: ParsedDat) -> None:
    """Read the ``Key:Value`` fields of a DOSCenter DAT header."""
    values: dict[str, str] = {}
    for line in body.splitlines():
        key, separator, value = line.partition(":")
        if not separator:
            continue
        values[key.strip().casefold()] = value.strip()
    parsed.name = values.get("name", "")
    # Some DOSCenter files carry the date in ``Date``; it is still useful as
    # the cached catalogue version when no explicit Version field is present.
    parsed.version = values.get("version") or values.get("date", "")


def _parse_text_lines(lines) -> ParsedDat:
    parsed = ParsedDat()
    buffer: list[str] = []
    depth = 0
    block_type = ""
    is_doscenter = False
    for line in lines:
        if depth == 0:
            match = re.match(
                r"(?i)^\s*(clrmamepro|mame|doscenter|game|machine)\s*\(",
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
            if (
                is_doscenter
                and block_type == "game"
                and re.match(r"(?i)^\s*file\s*\(", line)
            ):
                # DOSCenter file records are single-line and may contain
                # unbalanced parentheses in unquoted names; do not let them
                # change the enclosing game block depth.
                continue
            depth += _paren_delta(line)
            if depth > 0:
                continue

        block = "".join(buffer)
        start = block.find("(")
        end = block.rfind(")")
        if start >= 0 and end > start:
            body = block[start + 1 : end]
            if block_type == "doscenter":
                _parse_doscenter_header(body, parsed)
                is_doscenter = True
            elif block_type in {"clrmamepro", "mame"}:
                attrs = _parse_attributes(body)
                parsed.name = attrs.get("name", "")
                parsed.version = attrs.get("version", "")
                if block_type == "mame":
                    parsed.is_mame = True
            else:
                _parse_game_body(body, parsed, doscenter=is_doscenter)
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


def resolve_variant_groups(
    entries,
    mapping: dict[str, str] | None = None,
    *,
    mapping_for=None,
) -> dict[str, str]:
    """Return ``{entry name: variant group}`` for DAT entries.

    The downloaded Retool clone list is applied first; explicit ``cloneof``
    parent/child links then take precedence over it. ``mapping_for`` can
    provide a different clone mapping per entry (for supplemental DATs).
    """
    entries = list(entries)
    mapped: dict[str, str] = {}
    for entry in entries:
        name = _clone_field(entry, "name")
        clone_mapping = (
            mapping_for(entry) if mapping_for is not None else (mapping or {})
        )
        group = clone_mapping.get(normalize_clone_title(name))
        mapped[name] = group or _clone_field(entry, "variant_group")
    explicit = clone_family_groups(entries, mapped)
    groups: dict[str, str] = {}
    for entry in entries:
        name = _clone_field(entry, "name")
        clone_mapping = (
            mapping_for(entry) if mapping_for is not None else (mapping or {})
        )
        groups[name] = (
            explicit.get(name)
            or clone_mapping.get(normalize_clone_title(name))
            or _clone_field(entry, "variant_group")
        )
    return groups


def apply_variant_groups(entries: list[ParsedEntry], mapping: dict[str, str]) -> None:
    groups = resolve_variant_groups(entries, mapping)
    for entry in entries:
        group = groups.get(entry.name)
        if group:
            entry.variant_group = group
