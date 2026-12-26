"""Resolve MAME machine ROM sets into expected archive members.

The helper is shared by scanning, verification, import and download code so
``split``, ``non-merged`` and ``merged`` layouts are interpreted consistently
from the MAME ListXML/DAT metadata.  ROMs stored inside the parent archive are
resolved here; CHD/disk layout is exposed separately.
"""

from __future__ import annotations

from dataclasses import dataclass

SET_LAYOUT_NON_MERGED = "non-merged"
SET_LAYOUT_SPLIT = "split"
SET_LAYOUT_MERGED = "merged"
SET_LAYOUTS = (
    SET_LAYOUT_NON_MERGED,
    SET_LAYOUT_SPLIT,
    SET_LAYOUT_MERGED,
)


def normalize_set_layout(layout: str | None) -> str:
    """Return a supported Set layout name.

    ``nonmerged`` is accepted as an alias for ``non-merged``. Supported layouts
    are self-contained ``non-merged``, dependency-based ``split`` and
    parent/clone combined ``merged``.
    """
    value = (layout or SET_LAYOUT_NON_MERGED).strip().casefold()
    value = value.replace("_", "-")
    if value == "nonmerged":
        value = SET_LAYOUT_NON_MERGED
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
    archive_machine: str = ""
    family: tuple[str, ...] = ()
    members: tuple[MameSetMember, ...] = ()
    disks: tuple[MameSetMember, ...] = ()
    dependencies: tuple[str, ...] = ()
    embedded_dependencies: tuple[str, ...] = ()
    conflicts: tuple[MameSetConflict, ...] = ()
    cloneof: str = ""
    romof: str = ""

    @property
    def zip_name(self) -> str:
        return f"{self.archive_machine or self.machine}.zip"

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
        remain external archives.  Merged sets combine the parent and clone
        ROMs in the parent archive, while BIOS/device/romof dependencies remain
        external archives.
        """
        if self.layout == SET_LAYOUT_SPLIT:
            return self.dependencies
        if self.layout == SET_LAYOUT_MERGED:
            family = set(self.family)
            family.add(self.machine)
            if self.archive_machine:
                family.add(self.archive_machine)
            return tuple(
                dependency
                for dependency in self.dependencies
                if dependency not in family
            )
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
        self.clone_children: dict[str, list[str]] = {}
        for name, machine in self.machines.items():
            parent = (getattr(machine, "cloneof", "") or "").strip()
            if parent:
                self.clone_children.setdefault(parent, []).append(name)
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

    @classmethod
    def from_dat_file_machine(
        cls,
        dat_file,
        machine_name: str,
        layout: str = SET_LAYOUT_NON_MERGED,
    ) -> "MameSetResolver":
        """Load only the machines/entries needed for one machine definition.

        Avoids reading the full hundreds-of-thousands-entry MAME DAT just to
        render one catalogue game or resolve its parent/clone/device graph.
        """
        from apps.dats.models import DatGame, DatMachine

        layout = normalize_set_layout(layout)
        machine_name = (machine_name or "").strip()
        if not machine_name:
            raise KeyError("Unknown MAME machine ''")
        loaded: dict[str, object] = {}

        def fetch(names) -> None:
            wanted = [
                name
                for name in dict.fromkeys(names)
                if name and name not in loaded
            ]
            if not wanted:
                return
            for machine in DatMachine.objects.filter(
                dat=dat_file, name__in=wanted
            ):
                loaded[machine.name] = machine

        fetch([machine_name])
        if machine_name not in loaded:
            raise KeyError(f"Unknown MAME machine {machine_name!r}")

        if layout == SET_LAYOUT_MERGED:
            root = machine_name
            seen: set[str] = set()
            while root not in seen:
                seen.add(root)
                fetch([root])
                current = loaded.get(root)
                parent = (
                    getattr(current, "cloneof", "") or ""
                ).strip()
                if not parent or parent in seen:
                    break
                fetch([parent])
                parent_machine = loaded.get(parent)
                if parent_machine is None:
                    break
                if getattr(parent_machine, "is_bios", False) or getattr(
                    parent_machine, "is_device", False
                ):
                    break
                root = parent
            family_list = [root]
            seen_family = {root}
            frontier = [root]
            while frontier:
                children = list(
                    DatMachine.objects.filter(
                        dat=dat_file, cloneof__in=frontier
                    ).values_list("name", flat=True)
                )
                frontier = []
                for child in children:
                    if not child or child in seen_family:
                        continue
                    seen_family.add(child)
                    family_list.append(child)
                    frontier.append(child)
            fetch(family_list)

        queue_names = [machine_name]
        processed: set[str] = set()
        while queue_names:
            batch = [
                name
                for name in dict.fromkeys(queue_names)
                if name and name not in processed
            ]
            fetch(batch)
            next_names: list[str] = []
            for name in batch:
                if name in processed:
                    continue
                processed.add(name)
                machine = loaded.get(name)
                if machine is None:
                    continue
                refs: list[str] = []
                for value in (
                    getattr(machine, "romof", ""),
                    getattr(machine, "cloneof", ""),
                    getattr(machine, "sampleof", ""),
                ):
                    value = (value or "").strip()
                    if value and value != name and value not in refs:
                        refs.append(value)
                for value in getattr(machine, "device_refs", None) or ():
                    value = (value or "").strip()
                    if value and value != name and value not in refs:
                        refs.append(value)
                for ref in refs:
                    if ref not in processed and ref not in next_names:
                        next_names.append(ref)
            queue_names = next_names

        needed = list(loaded.keys())
        entries = list(
            DatGame.objects.filter(dat=dat_file, name__in=needed)
        )
        return cls(loaded.values(), entries)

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

    def root_machine(self, machine_name: str) -> str:
        """Return the parent/root machine of a parent-clone family."""
        seen: set[str] = set()
        current = machine_name
        while current not in seen:
            seen.add(current)
            machine = self.machines.get(current)
            parent = (
                (getattr(machine, "cloneof", "") or "").strip()
                if machine is not None
                else ""
            )
            parent_machine = self.machines.get(parent)
            if (
                not parent
                or parent_machine is None
                or parent in seen
                or getattr(parent_machine, "is_bios", False)
                or getattr(parent_machine, "is_device", False)
            ):
                break
            current = parent
        return current

    def clone_family(self, machine_name: str) -> tuple[str, ...]:
        """Root machine and every clone below it in the same family."""
        root = self.root_machine(machine_name)
        family = [root]
        queue = [root]
        while queue:
            current = queue.pop(0)
            for child in self.clone_children.get(current, ()):
                if child in family:
                    continue
                family.append(child)
                queue.append(child)
        return tuple(family)

    def sample_set(self, machine_name: str) -> tuple[str, tuple[str, ...]]:
        """Resolve the MAME sample pack name and required sample names."""
        machine_name = (machine_name or "").strip()
        machine = self.machines.get(machine_name)
        if machine is None:
            return "", ()
        own = tuple(
            str(name).strip()
            for name in (getattr(machine, "samples", None) or ())
            if str(name).strip()
        )
        sampleof = (getattr(machine, "sampleof", "") or "").strip()
        if sampleof and sampleof != machine_name:
            target = self.machines.get(sampleof)
            names = (
                tuple(
                    str(name).strip()
                    for name in (getattr(target, "samples", None) or ())
                    if str(name).strip()
                )
                if target is not None
                else ()
            )
            return sampleof, names or own
        if own or sampleof == machine_name:
            return sampleof or machine_name, own
        return "", ()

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

        if layout == SET_LAYOUT_MERGED:
            archive_machine = self.root_machine(machine_name)
            family = self.clone_family(archive_machine)
            for family_machine in family:
                for entry in self.entries_by_machine.get(
                    family_machine, ()
                ):
                    if (entry.merge or "").strip():
                        continue
                    member = _member_from_entry(entry, family_machine)
                    if member.is_disk:
                        disks.add(member)
                    else:
                        members.add(member)
            dependencies = tuple(
                dependency
                for dependency in self._dependencies(machine_name)
                if dependency not in family
            )
            return MameSetDefinition(
                machine=machine_name,
                layout=layout,
                archive_machine=archive_machine,
                family=family,
                members=tuple(members.members),
                disks=tuple(disks.members),
                dependencies=dependencies,
                embedded_dependencies=(),
                conflicts=tuple(members.conflicts),
                cloneof=(getattr(machine, "cloneof", "") or "").strip(),
                romof=(getattr(machine, "romof", "") or "").strip(),
            )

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
            archive_machine=machine_name,
            family=(machine_name,),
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
