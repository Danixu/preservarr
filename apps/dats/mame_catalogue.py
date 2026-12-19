"""Read helpers for the Arcade MAME catalogue UI.

Arcade BIOS and device machines are not catalogue ``Game`` rows.  They are
resolved from the persisted MAME machine metadata and exposed as
dependencies, together with known ``nodump``/``baddump`` and optional states.
"""

from __future__ import annotations

from apps.dats.mame_sets import MameSetResolver, normalize_set_layout
from apps.dats.mame_source import is_mame_platform, normalize_mame_version
from apps.dats.models import DatFile
from apps.games.models import Game


def expected_zip_name(game) -> str:
    short_name = (getattr(game, "short_name", "") or "").strip()
    return f"{short_name}.zip" if short_name else ""


def _primary_dat(platform) -> DatFile | None:
    return DatFile.objects.filter(platform=platform, is_primary=True).first()


def arcade_set_definition(game):
    """Resolved MAME set definition for one catalogue game, if available."""
    platform = getattr(game, "platform", None)
    if platform is None or not is_mame_platform(platform):
        return None
    short_name = (getattr(game, "short_name", "") or "").strip()
    dat_file = _primary_dat(platform)
    if not short_name or dat_file is None:
        return None
    try:
        layout = normalize_set_layout(
            getattr(platform, "set_layout", "non-merged")
        )
    except ValueError:
        layout = "non-merged"
    try:
        resolver = MameSetResolver.from_dat_file_machine(
            dat_file, short_name, layout=layout
        )
        return resolver.definition(short_name, layout=layout)
    except (KeyError, ValueError):
        return None


def _dependency_kind(machine, *, cloneof: str = "", romof: str = "") -> str:
    name = (getattr(machine, "name", "") or "").strip()
    if getattr(machine, "is_bios", False):
        return "bios"
    if getattr(machine, "is_device", False):
        return "device"
    if cloneof and name == cloneof:
        return "parent"
    if romof and name == romof:
        return "parent"
    return "dependency"


def arcade_dependency_context(game) -> dict | None:
    """Dependencies and known states for one Arcade game, if any."""
    platform = getattr(game, "platform", None)
    if platform is None or not is_mame_platform(platform):
        return None
    short_name = (getattr(game, "short_name", "") or "").strip()
    dat_file = _primary_dat(platform)
    if not short_name or dat_file is None:
        return {
            "short_name": short_name,
            "zip_name": expected_zip_name(game),
            "layout": getattr(platform, "set_layout", "non-merged"),
            "archive_machine": short_name,
            "mame_version": normalize_mame_version(
                getattr(platform, "mame_version", "")
            ),
            "required_count": 0,
            "optional_count": 0,
            "nodump_count": 0,
            "disk_count": 0,
            "sample_set": "",
            "sample_names": [],
            "dependencies": [],
            "known_states": [],
            "unknown_machine": True,
        }
    layout = normalize_set_layout(getattr(platform, "set_layout", "non-merged"))
    try:
        resolver = MameSetResolver.from_dat_file_machine(
            dat_file, short_name, layout=layout
        )
        definition = resolver.definition(short_name, layout=layout)
    except (KeyError, ValueError):
        return {
            "short_name": short_name,
            "zip_name": expected_zip_name(game),
            "layout": layout,
            "archive_machine": short_name,
            "mame_version": normalize_mame_version(
                getattr(platform, "mame_version", "")
                or getattr(dat_file, "version", "")
            ),
            "required_count": 0,
            "optional_count": 0,
            "nodump_count": 0,
            "disk_count": 0,
            "sample_set": "",
            "sample_names": [],
            "dependencies": [],
            "known_states": [],
            "unknown_machine": True,
        }

    machine = resolver.machines.get(short_name)
    dependency_names: list[str] = []
    for value in (
        getattr(machine, "cloneof", "") if machine is not None else "",
        getattr(machine, "romof", "") if machine is not None else "",
        getattr(machine, "device_refs", None) if machine is not None else (),
        *definition.dependencies,
    ):
        if isinstance(value, (list, tuple)):
            candidates = value
        else:
            candidates = (value,)
        for candidate in candidates:
            name = (candidate or "").strip()
            if name and name != short_name and name not in dependency_names:
                dependency_names.append(name)

    dependency_games = {
        row.short_name: row.pk
        for row in Game.objects.filter(
            platform=platform, short_name__in=dependency_names
        ).only("pk", "short_name")
    }
    dependencies = []
    for name in dependency_names:
        dep_machine = resolver.machines.get(name)
        kind = _dependency_kind(
            dep_machine,
            cloneof=getattr(machine, "cloneof", "") if machine else "",
            romof=getattr(machine, "romof", "") if machine else "",
        )
        if dep_machine is None:
            kind = "dependency"
        dependencies.append(
            {
                "short_name": name,
                "title": (
                    (getattr(dep_machine, "description", "") or "").strip()
                    or name
                ),
                "kind": kind,
                "is_bios": bool(
                    getattr(dep_machine, "is_bios", False)
                ),
                "is_device": bool(
                    getattr(dep_machine, "is_device", False)
                ),
                "game_id": dependency_games.get(name),
                "external": name in definition.external_dependencies,
            }
        )

    known_states = []
    seen_members = set()
    for member in (*definition.members, *definition.disks):
        status = (member.status or "").strip().casefold()
        if status not in {"nodump", "baddump"} and not member.optional:
            continue
        key = (member.name, status, member.optional)
        if key in seen_members:
            continue
        seen_members.add(key)
        if status == "nodump":
            state = "nodump"
        elif status == "baddump":
            state = "baddump"
        else:
            state = "optional"
        known_states.append(
            {
                "name": member.name,
                "state": state,
                "optional": member.optional,
                "is_disk": member.is_disk,
                "region": member.region,
                "size": member.size,
            }
        )

    sample_set_name, sample_names = resolver.sample_set(short_name)
    return {
        "short_name": short_name,
        "zip_name": expected_zip_name(game),
        "layout": layout,
        "archive_machine": (
            (definition.archive_machine or short_name)
            if layout == "merged"
            else short_name
        ),
        "sample_set": sample_set_name,
        "sample_names": list(sample_names),
        "mame_version": normalize_mame_version(
            getattr(platform, "mame_version", "")
            or getattr(dat_file, "version", "")
        ),
        "required_count": len(definition.required_members),
        "optional_count": len(definition.optional_members),
        "nodump_count": len(definition.known_missing_members),
        "disk_count": len(definition.disks),
        "dependencies": dependencies,
        "known_states": known_states,
        "unknown_machine": False,
    }


__all__ = [
    "arcade_dependency_context",
    "expected_zip_name",
]
