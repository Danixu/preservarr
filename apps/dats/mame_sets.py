"""Resolve MAME machine ROM sets into expected archive members.

The helper is shared by scanning, verification, import and download code so
``split``, ``non-merged`` and ``merged`` layouts are interpreted consistently
from the MAME ListXML/DAT metadata.  ROMs stored inside the parent archive are
resolved here; CHD/disk layout is exposed separately.
"""

from __future__ import annotations

from collections import OrderedDict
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


_MACHINE_RESOLVER_CACHE: dict[int, tuple[tuple, OrderedDict]] = {}
_MACHINE_RESOLVER_CACHE_SIZE = 256


def dat_file_cache_signature(dat_file) -> tuple:
    """Fields that change whenever a DAT or its clone list is replaced."""
    return (
        getattr(dat_file, "pk", None),
        getattr(dat_file, "name", ""),
        getattr(dat_file, "version", ""),
        getattr(dat_file, "checksum", ""),
        getattr(dat_file, "entry_count", 0),
        getattr(dat_file, "updated_at", None),
        getattr(dat_file, "clone_list_checksum", ""),
        getattr(dat_file, "clone_list_updated_at", None),
    )


def invalidate_mame_set_cache(platform_id: int | None = None) -> None:
    """Drop cached targeted MAME resolvers."""
    if platform_id is None:
        _MACHINE_RESOLVER_CACHE.clear()
    else:
        _MACHINE_RESOLVER_CACHE.pop(int(platform_id), None)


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
        Resolvers are cached per platform/DAT signature because detail pages,
        verification and imports usually request the same machines repeatedly.
        """
        from apps.dats.models import DatGame, DatMachine

        layout = normalize_set_layout(layout)
        machine_name = (machine_name or "").strip()
        if not machine_name:
            raise KeyError("Unknown MAME machine ''")
        cache_key = None
        cache_bucket = None
        platform_id = getattr(dat_file, "platform_id", None)
        dat_pk = getattr(dat_file, "pk", None)
        if platform_id is not None and dat_pk is not None:
            signature = dat_file_cache_signature(dat_file)
            bucket = _MACHINE_RESOLVER_CACHE.get(platform_id)
            if bucket is None or bucket[0] != signature:
                bucket = (signature, OrderedDict())
                _MACHINE_RESOLVER_CACHE[platform_id] = bucket
            cache_key = (machine_name, layout)
            cached = bucket[1].get(cache_key)
            if cached is not None:
                bucket[1].move_to_end(cache_key)
                return cached
            cache_bucket = bucket

        loaded: dict[str, object] = {}

        def fetch(names) -> None:
            wanted = [
                name
                for name in dict.fromkeys(names)
                if name and name not in loaded
            ]
            if not wanted:
                return
            for start in range(0, len(wanted), 500):
                chunk = wanted[start : start + 500]
                for machine in DatMachine.objects.filter(
                    dat=dat_file, name__in=chunk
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
                children = []
                for start in range(0, len(frontier), 500):
                    chunk = frontier[start : start + 500]
                    children.extend(
                        DatMachine.objects.filter(
                            dat=dat_file, cloneof__in=chunk
                        )
                    )
                frontier = []
                for child in children:
                    name = child.name
                    if not name or name in seen_family:
                        continue
                    seen_family.add(name)
                    family_list.append(name)
                    loaded[name] = child
                    frontier.append(name)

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
            DatGame.objects.filter(dat=dat_file, name__in=needed).only(
                "name",
                "rom_name",
                "size",
                "crc",
                "md5",
                "sha1",
                "region",
                "rom_region",
                "optional",
                "status",
                "merge",
                "is_disk",
            )
        )
        resolver = cls(loaded.values(), entries)
        if cache_bucket is not None and cache_key is not None:
            cache_bucket[1][cache_key] = resolver
            if len(cache_bucket[1]) > _MACHINE_RESOLVER_CACHE_SIZE:
                cache_bucket[1].popitem(last=False)
        return resolver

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


def mame_required_disks_and_samples(dat_file, machine_names, layout: str):
    """Batch required disks and sample sets for many machines from the DB.

    Only machine metadata and disk entries are read (never all ROM entries).
    The result matches ``MameSetResolver.definition(...).disks`` filtered to
    required members and ``sample_set()`` for each existing machine.
    """
    from apps.dats.models import DatGame, DatMachine

    layout = normalize_set_layout(layout)
    requested: list[str] = []
    seen_requested: set[str] = set()
    for value in machine_names:
        name = (value or "").strip()
        if name and name not in seen_requested:
            seen_requested.add(name)
            requested.append(name)
    if not requested:
        return {}, {}

    info: dict[str, dict | None] = {}

    def fetch(names) -> None:
        wanted = [
            name
            for name in dict.fromkeys(names)
            if name and name not in info
        ]
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            found = {
                name: {
                    "cloneof": (cloneof or "").strip(),
                    "is_bios": bool(is_bios),
                    "is_device": bool(is_device),
                    "device_refs": tuple(
                        ref
                        for ref in (
                            (value or "").strip()
                            for value in (device_refs or ())
                        )
                        if ref
                    ),
                    "samples": tuple(
                        str(value).strip()
                        for value in (samples or ())
                        if str(value).strip()
                    ),
                    "sampleof": (sampleof or "").strip(),
                }
                for (
                    name,
                    cloneof,
                    sampleof,
                    is_bios,
                    is_device,
                    device_refs,
                    samples,
                ) in DatMachine.objects.filter(
                    dat=dat_file, name__in=chunk
                ).values_list(
                    "name",
                    "cloneof",
                    "sampleof",
                    "is_bios",
                    "is_device",
                    "device_refs",
                    "samples",
                )
            }
            for name in chunk:
                info[name] = found.get(name)

    fetch(requested)
    existing = [name for name in requested if info.get(name) is not None]
    if not existing:
        return {}, {}

    needed_order: dict[str, list[str]] = {}
    if layout == SET_LAYOUT_NON_MERGED:
        # Discover the full device closure; then keep the same depth-first
        # machine order used by MameSetResolver._embed_device_roms so that
        # duplicate entries combine exactly like the resolver.
        pending: set[str] = {
            ref
            for name in existing
            for ref in info[name]["device_refs"]
        }
        visited: set[str] = set()
        while pending:
            missing = [name for name in pending if name not in info]
            if missing:
                fetch(missing)
            next_pending: set[str] = set()
            for ref in pending:
                if ref in visited:
                    continue
                visited.add(ref)
                machine = info.get(ref)
                if machine is None:
                    continue
                for child in machine["device_refs"]:
                    if child not in visited:
                        next_pending.add(child)
            pending = next_pending

        for name in existing:
            order = [name]
            seen = {name}
            stack = list(reversed(info[name]["device_refs"]))
            while stack:
                ref = stack.pop()
                if not ref or ref in seen:
                    continue
                seen.add(ref)
                machine = info.get(ref)
                if machine is None:
                    continue
                order.append(ref)
                for child in reversed(machine["device_refs"]):
                    stack.append(child)
            needed_order[name] = order
    elif layout == SET_LAYOUT_SPLIT:
        for name in existing:
            needed_order[name] = [name]
    else:
        frontier: set[str] = {
            info[name]["cloneof"]
            for name in existing
            if info[name]["cloneof"]
        }
        while frontier:
            missing = [name for name in frontier if name not in info]
            if missing:
                fetch(missing)
            next_frontier: set[str] = set()
            for parent in frontier:
                parent_info = info.get(parent)
                if parent_info is None:
                    continue
                if parent_info["is_bios"] or parent_info["is_device"]:
                    continue
                grandparent = parent_info["cloneof"]
                if grandparent and grandparent not in info:
                    next_frontier.add(grandparent)
            frontier = next_frontier

        def root_for(name: str) -> str:
            seen: set[str] = set()
            current = name
            while current not in seen:
                seen.add(current)
                current_info = info.get(current)
                parent = (
                    current_info["cloneof"] if current_info else ""
                )
                if not parent or parent in seen:
                    break
                parent_info = info.get(parent)
                if (
                    parent_info is None
                    or parent_info["is_bios"]
                    or parent_info["is_device"]
                ):
                    break
                current = parent
            return current

        roots = {name: root_for(name) for name in existing}
        families: dict[str, list[str]] = {}
        for root in set(roots.values()):
            family = [root]
            seen_family = {root}
            frontier = [root]
            while frontier:
                children: list[str] = []
                for start in range(0, len(frontier), 500):
                    chunk = frontier[start : start + 500]
                    children.extend(
                        DatMachine.objects.filter(
                            dat=dat_file, cloneof__in=chunk
                        ).values_list("name", flat=True)
                    )
                frontier = []
                for child in children:
                    if not child or child in seen_family:
                        continue
                    seen_family.add(child)
                    family.append(child)
                    frontier.append(child)
            families[root] = family
        for name in existing:
            needed_order[name] = families[roots[name]]

    needed_union = {
        machine for order in needed_order.values() for machine in order
    }
    disk_query = DatGame.objects.filter(dat=dat_file, is_disk=True)
    if len(needed_union) <= 500:
        disk_query = disk_query.filter(name__in=needed_union)
    entries_by_machine: dict[str, list[MameSetMember]] = {}
    for (
        machine_name,
        rom_name,
        size,
        crc,
        md5,
        sha1,
        region,
        rom_region,
        optional,
        status,
        merge,
    ) in disk_query.values_list(
        "name",
        "rom_name",
        "size",
        "crc",
        "md5",
        "sha1",
        "region",
        "rom_region",
        "optional",
        "status",
        "merge",
    ):
        if machine_name not in needed_union:
            continue
        entries_by_machine.setdefault(machine_name, []).append(
            MameSetMember(
                name=(rom_name or "").strip(),
                size=size,
                crc=(crc or "").strip().upper(),
                md5=(md5 or "").strip().upper(),
                sha1=(sha1 or "").strip().upper(),
                region=(rom_region or region or "").strip(),
                optional=bool(optional),
                status=(status or "").strip().casefold(),
                merge=(merge or "").strip(),
                source=machine_name,
                is_disk=True,
            )
        )

    disks_by_name: dict[str, tuple[MameSetMember, ...]] = {}
    for name in existing:
        collector = _MemberCollector()
        for machine_name in needed_order[name]:
            for member in entries_by_machine.get(machine_name, ()):
                if layout == SET_LAYOUT_MERGED and member.merge:
                    continue
                collector.add(member)
        disks_by_name[name] = tuple(
            member for member in collector.members if member.required
        )

    sample_targets = {
        info[name]["sampleof"]
        for name in existing
        if info[name]["sampleof"]
        and info[name]["sampleof"] != name
        and info[name]["sampleof"] not in info
    }
    if sample_targets:
        fetch(sample_targets)
    samples_by_name: dict[str, tuple[str, tuple[str, ...]]] = {}
    for name in existing:
        machine = info[name]
        own = machine["samples"]
        sampleof = machine["sampleof"]
        if sampleof and sampleof != name:
            target = info.get(sampleof)
            target_samples = target["samples"] if target else ()
            samples_by_name[name] = (
                sampleof,
                target_samples or own,
            )
        elif own or sampleof == name:
            samples_by_name[name] = (sampleof or name, own)
        else:
            samples_by_name[name] = ("", ())
    return disks_by_name, samples_by_name
