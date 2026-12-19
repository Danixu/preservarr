"""Resolve MAME machine ROM sets into expected archive members.

The helper is shared by scanning, verification, import and download code so
``split`` and ``non-merged`` layouts are interpreted consistently from the
MAME ListXML/DAT metadata.  Only ROMs stored inside ``<short_name>.zip`` are
resolved here; CHD/disk layout is exposed separately and left for the CHD
phase.
"""

from __future__ import annotations

from dataclasses import dataclass

SET_LAYOUT_NON_MERGED = "non-merged"
SET_LAYOUT_SPLIT = "split"
SET_LAYOUTS = (SET_LAYOUT_NON_MERGED, SET_LAYOUT_SPLIT)


def normalize_set_layout(layout: str | None) -> str:
    """Return a supported Set layout name.

    ``nonmerged`` is accepted as an alias for ``non-merged``.  ``merged`` is
    intentionally rejected: the application supports split and non-merged
    sets (non-merged is the self-contained default) while full merged sets
    belong to a later phase.
    """
    value = (layout or SET_LAYOUT_NON_MERGED).strip().casefold()
    value = value.replace("_", "-")
    if value == "nonmerged":
        value = SET_LAYOUT_NON_MERGED
    if value == "merged":
        raise ValueError(
            "The merged MAME set layout is not supported yet; use "
            "'non-merged' or 'split'."
        )
    if value not in SET_LAYOUTS:
        choices = ", ".join(SET_LAYOUTS)
        raise ValueError(f"Unknown MAME set layout {layout!r}; use {choices}.")
    return value


@dataclass(frozen=True, slots=True)
class MameSetMember:
    """One file expected in (or associated with) a MAME machine set."""

    name: str
    size: int | None = None
    crc: str = ""
    md5: str = ""
    sha1: str = ""
    region: str = ""
    optional: bool = False
    status: str = ""
    merge: str = ""
    source: str = ""
    is_disk: bool = False

    @property
    def required(self) -> bool:
        """Whether the file is required for a complete runnable set."""
        return not self.optional and self.status != "nodump"

    @property
    def known_missing(self) -> bool:
        """Whether MAME knows no good dump exists yet (``nodump``)."""
        return self.status == "nodump"

    @property
    def needs_redump(self) -> bool:
        """Whether the file is usable but known to be a bad dump."""
        return self.status == "baddump"


@dataclass(frozen=True, slots=True)
class MameSetConflict:
    """Two distinct files claim the same member name in one archive."""

    name: str
    existing: MameSetMember
    incoming: MameSetMember


@dataclass(frozen=True, slots=True)
class MameSetDefinition:
    """Resolved ROM files and machine dependencies for one MAME set."""

    machine: str
    layout: str
    members: tuple[MameSetMember, ...] = ()
    disks: tuple[MameSetMember, ...] = ()
    dependencies: tuple[str, ...] = ()
    embedded_dependencies: tuple[str, ...] = ()
    conflicts: tuple[MameSetConflict, ...] = ()
    cloneof: str = ""
    romof: str = ""

    @property
    def zip_name(self) -> str:
        return f"{self.machine}.zip"

    @property
    def required_members(self) -> tuple[MameSetMember, ...]:
        return tuple(member for member in self.members if member.required)

    @property
    def optional_members(self) -> tuple[MameSetMember, ...]:
        return tuple(member for member in self.members if member.optional)

    @property
    def known_missing_members(self) -> tuple[MameSetMember, ...]:
        return tuple(
            member for member in self.members if member.known_missing
        )

    @property
    def external_dependencies(self) -> tuple[str, ...]:
        """Machine archives that must exist separately for this layout.

        Non-merged sets embed all required ROMs (including parent/BIOS entries
        from the machine's ListXML and device ROMs) in the game archive.  Split
        sets omit shared parent/BIOS entries and device ROMs, so those machines
        remain external archives.
        """
        if self.layout == SET_LAYOUT_SPLIT:
            return self.dependencies
        return ()


def _member_from_entry(entry, source: str) -> MameSetMember:
    return MameSetMember(
        name=(entry.rom_name or "").strip(),
        size=entry.size,
        crc=(entry.crc or "").strip().upper(),
        md5=(entry.md5 or "").strip().upper(),
        sha1=(entry.sha1 or "").strip().upper(),
        region=(entry.rom_region or entry.region or "").strip(),
        optional=bool(entry.optional),
        status=(entry.status or "").strip().casefold(),
        merge=(entry.merge or "").strip(),
        source=source,
        is_disk=bool(entry.is_disk),
    )


def _same_member_content(existing: MameSetMember, incoming: MameSetMember) -> bool:
    if existing.size != incoming.size:
        return False
    for left, right in (
        (existing.crc, incoming.crc),
        (existing.md5, incoming.md5),
        (existing.sha1, incoming.sha1),
    ):
        if left and right and left != right:
            return False
    return True


def _combine_members(
    existing: MameSetMember, incoming: MameSetMember
) -> MameSetMember:
    return MameSetMember(
        name=existing.name,
        size=existing.size,
        crc=existing.crc or incoming.crc,
        md5=existing.md5 or incoming.md5,
        sha1=existing.sha1 or incoming.sha1,
        region=existing.region or incoming.region,
        optional=existing.optional and incoming.optional,
        status=existing.status or incoming.status,
        merge=existing.merge or incoming.merge,
        source=existing.source or incoming.source,
        is_disk=existing.is_disk,
    )


class _MemberCollector:
    def __init__(self) -> None:
        self.members: list[MameSetMember] = []
        self._by_name: dict[str, MameSetMember] = {}
        self.conflicts: list[MameSetConflict] = []

    def add(self, member: MameSetMember) -> None:
        if not member.name:
            return
        current = self._by_name.get(member.name)
        if current is None:
            self._by_name[member.name] = member
            self.members.append(member)
            return
        if _same_member_content(current, member):
            combined = _combine_members(current, member)
            self._by_name[member.name] = combined
            index = self.members.index(current)
            self.members[index] = combined
            return
        conflict = MameSetConflict(
            name=member.name, existing=current, incoming=member
        )
        if conflict not in self.conflicts:
            self.conflicts.append(conflict)


class MameSetResolver:
    """Pre-index one MAME DAT (parsed or database models) for set lookups."""

    def __init__(self, machines=(), entries=()):
        self.machines = {machine.name: machine for machine in machines}
        self.entries_by_machine: dict[str, list] = {}
        self.disk_entries_by_name: dict[str, list] = {}
        for entry in entries:
            rom_name = (entry.rom_name or "").strip()
            if not rom_name:
                continue
            self.entries_by_machine.setdefault(entry.name, []).append(entry)
            if getattr(entry, "is_disk", False):
                self.disk_entries_by_name.setdefault(
                    rom_name.casefold(), []
                ).append(entry)

    @classmethod
    def from_parsed_dat(cls, parsed) -> "MameSetResolver":
        return cls(parsed.machines, parsed.entries)

    @classmethod
    def from_dat_file(cls, dat_file) -> "MameSetResolver":
        return cls(dat_file.machines.all(), dat_file.entries.all())

    def _references(self, machine_name: str) -> list[str]:
        machine = self.machines.get(machine_name)
        if machine is None:
            return []
        references: list[str] = []
        for value in (
            getattr(machine, "romof", ""),
            getattr(machine, "cloneof", ""),
            *(getattr(machine, "device_refs", None) or ()),
        ):
            name = (value or "").strip()
            if name and name != machine_name and name not in references:
                references.append(name)
        return references

    def _dependencies(self, machine_name: str) -> tuple[str, ...]:
        seen = {machine_name}
        queue = self._references(machine_name)
        dependencies: list[str] = []
        while queue:
            name = queue.pop(0)
            if name in seen:
                continue
            seen.add(name)
            machine = self.machines.get(name)
            if machine is None:
                continue
            if self.entries_by_machine.get(name):
                dependencies.append(name)
            queue.extend(self._references(name))
        return tuple(dependencies)

    def _embed_device_roms(
        self,
        machine_name: str,
        members: _MemberCollector,
        disks: _MemberCollector,
    ) -> tuple[str, ...]:
        embedded: list[str] = []
        visited = {machine_name}

        def visit(ref_name: str) -> None:
            ref_name = (ref_name or "").strip()
            if not ref_name or ref_name in visited:
                return
            visited.add(ref_name)
            machine = self.machines.get(ref_name)
            if machine is None:
                return
            entries = self.entries_by_machine.get(ref_name, ())
            if entries:
                for entry in entries:
                    member = _member_from_entry(entry, ref_name)
                    if member.is_disk:
                        disks.add(member)
                    else:
                        members.add(member)
                embedded.append(ref_name)
            for nested in getattr(machine, "device_refs", None) or ():
                visit(nested)

        machine = self.machines.get(machine_name)
        if machine is not None:
            for ref_name in getattr(machine, "device_refs", None) or ():
                visit(ref_name)
        return tuple(embedded)

    def definition(
        self, machine_name: str, layout: str = SET_LAYOUT_NON_MERGED
    ) -> MameSetDefinition:
        machine = self.machines.get(machine_name)
        if machine is None:
            raise KeyError(f"Unknown MAME machine {machine_name!r}")
        layout = normalize_set_layout(layout)
        members = _MemberCollector()
        disks = _MemberCollector()
        embedded: tuple[str, ...] = ()

        for entry in self.entries_by_machine.get(machine_name, ()):
            if layout == SET_LAYOUT_SPLIT and (entry.merge or "").strip():
                # Shared parent/BIOS files stay in the dependency archive.
                if entry.is_disk:
                    disks.add(_member_from_entry(entry, machine_name))
                continue
            member = _member_from_entry(entry, machine_name)
            if member.is_disk:
                disks.add(member)
            else:
                members.add(member)

        if layout == SET_LAYOUT_NON_MERGED:
            embedded = self._embed_device_roms(
                machine_name, members, disks
            )

        return MameSetDefinition(
            machine=machine_name,
            layout=layout,
            members=tuple(members.members),
            disks=tuple(disks.members),
            dependencies=self._dependencies(machine_name),
            embedded_dependencies=embedded,
            conflicts=tuple(members.conflicts),
            cloneof=(getattr(machine, "cloneof", "") or "").strip(),
            romof=(getattr(machine, "romof", "") or "").strip(),
        )


def mame_set_definition(
    machine_name: str,
    *,
    machines=(),
    entries=(),
    layout: str = SET_LAYOUT_NON_MERGED,
) -> MameSetDefinition:
    """Resolve one MAME machine from iterables of machine/entry objects."""
    return MameSetResolver(machines, entries).definition(
        machine_name, layout=layout
    )
