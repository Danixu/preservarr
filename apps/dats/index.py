"""Shared DAT entry index and matching rules.

Every module that needs DAT metadata should resolve it through this index so
clone groups, P/C links, disc/side markers and title normalisation behave the
same in imports, scans, duplicates, renaming, playlists and downloads.
"""

from __future__ import annotations

from pathlib import Path

from apps.games.catalogue import (
    CatalogueRules,
    family_key,
    selected_family_entries,
)
from apps.games.titles import (
    normalize_dat_title,
    normalize_exact_title,
    normalize_loose_title,
    normalize_release_title,
)

_INDEX_CACHE: dict[int, tuple[tuple, "DatIndex"]] = {}


def invalidate_dat_index(platform_id: int | None = None) -> None:
    """Drop cached DAT indexes for one platform or all platforms."""
    if platform_id is None:
        _INDEX_CACHE.clear()
    else:
        _INDEX_CACHE.pop(int(platform_id), None)
    try:
        from apps.library.arcade import invalidate_arcade_index
    except Exception:  # pragma: no cover - app loading edge
        return
    invalidate_arcade_index(platform_id)


class DatEntry:
    """One DAT entry with the fields needed by the application."""

    __slots__ = (
        "name",
        "rom_name",
        "variant_group",
        "crc",
        "region",
        "size",
        "pk",
        "dat_id",
        "cloneof",
    )

    def __init__(
        self,
        name: str,
        rom_name: str = "",
        variant_group: str = "",
        *,
        crc: str = "",
        region: str = "",
        size: int | None = None,
        pk: int | None = None,
        dat_id: int | None = None,
        cloneof: str = "",
    ):
        self.name = name or ""
        self.rom_name = rom_name or ""
        self.variant_group = variant_group or ""
        self.crc = (crc or "").strip().upper()
        self.region = region or ""
        self.size = size
        self.pk = pk
        self.dat_id = dat_id
        self.cloneof = cloneof or ""

    @property
    def stem(self) -> str:
        return Path(self.rom_name or self.name).stem

    def __repr__(self) -> str:
        return f"DatEntry(name={self.name!r}, crc={self.crc!r})"


def _add(mapping: dict[str, list[DatEntry]], key: str, entry: DatEntry) -> None:
    if not key:
        return
    bucket = mapping.setdefault(key, [])
    if entry not in bucket:
        bucket.append(entry)


class DatIndex:
    """In-memory lookups over all DAT entries of a platform."""

    def __init__(self, entries=(), dat_files=(), rules=None):
        self.entries = list(entries)
        self.dat_files = list(dat_files)
        self.rules = rules or CatalogueRules(
            group_variants=True, group_versions=True, priority=()
        )
        self.by_crc: dict[str, list[DatEntry]] = {}
        self.by_name: dict[str, list[DatEntry]] = {}
        self.by_exact_stem: dict[str, list[DatEntry]] = {}
        self.by_dat_title: dict[str, list[DatEntry]] = {}
        self.by_loose: dict[str, list[DatEntry]] = {}
        self.by_release_title: dict[str, list[DatEntry]] = {}
        self.by_variant_group: dict[str, list[DatEntry]] = {}
        self.by_family: dict[str, list[DatEntry]] = {}
        for entry in self.entries:
            self._index(entry)

    def _index(self, entry: DatEntry) -> None:
        _add(self.by_crc, entry.crc, entry)
        _add(self.by_name, entry.name, entry)
        for value in (entry.name, entry.rom_name):
            if not value:
                continue
            stem = Path(value).stem
            _add(self.by_exact_stem, normalize_exact_title(stem), entry)
            _add(self.by_dat_title, normalize_dat_title(stem), entry)
            _add(self.by_loose, normalize_loose_title(stem), entry)
        _add(
            self.by_release_title,
            normalize_release_title(entry.name),
            entry,
        )
        _add(self.by_variant_group, entry.variant_group, entry)
        _add(
            self.by_family,
            family_key(entry.name, entry.variant_group, self.rules),
            entry,
        )

    @classmethod
    def for_platform(cls, platform, *, include_clones: bool = True):
        from apps.dats.models import DatGame
        from apps.dats.parsers import resolve_variant_groups
        from apps.dats.sync import _load_clone_mapping

        dat_files = list(
            platform.dat_files.order_by("-is_primary", "pk")
        )
        signature = (
            bool(include_clones),
            tuple(
                (
                    dat_file.pk,
                    dat_file.checksum,
                    dat_file.entry_count,
                    dat_file.clone_list_checksum,
                    dat_file.clone_list_updated_at,
                    dat_file.updated_at,
                )
                for dat_file in dat_files
            ),
        )
        cached = _INDEX_CACHE.get(platform.pk)
        if cached is not None and cached[0] == signature:
            return cached[1]
        if not dat_files:
            index = cls([], [])
            _INDEX_CACHE[platform.pk] = (signature, index)
            return index
        clone_maps = {
            dat_file.pk: (
                _load_clone_mapping(platform, dat_file)
                if include_clones
                else {}
            )
            for dat_file in dat_files
        }
        rows = (
            DatGame.objects.filter(dat__in=dat_files)
            .order_by("-dat__is_primary", "pk")
            .values(
                "pk",
                "dat_id",
                "name",
                "rom_name",
                "crc",
                "region",
                "variant_group",
                "cloneof",
                "size",
            )
        )
        raw = []
        for row in rows.iterator():
            item = dict(row)
            item["name"] = row["name"] or ""
            item["rom_name"] = row["rom_name"] or ""
            item["crc"] = (row["crc"] or "").strip().upper()
            item["region"] = row["region"] or ""
            item["variant_group"] = row["variant_group"] or ""
            item["cloneof"] = row["cloneof"] or ""
            raw.append(item)
        groups = resolve_variant_groups(
            raw,
            mapping_for=lambda item: clone_maps.get(item["dat_id"], {}),
        )
        entries = [
            DatEntry(
                name=item["name"],
                rom_name=item["rom_name"],
                variant_group=groups.get(item["name"], "")
                or item["variant_group"],
                crc=item["crc"],
                region=item["region"],
                size=item["size"],
                pk=item["pk"],
                dat_id=item["dat_id"],
                cloneof=item["cloneof"],
            )
            for item in raw
        ]
        index = cls(
            entries,
            dat_files,
            rules=CatalogueRules.for_platform(platform),
        )
        _INDEX_CACHE[platform.pk] = (signature, index)
        return index

    def first(self, mapping: dict[str, list[DatEntry]], key: str):
        values = mapping.get(key) or []
        return values[0] if values else None

    def match_payload(self, stem: str, known_crc: str = ""):
        """Resolve an imported payload by name first, then unambiguous loose
        title, then CRC."""
        entry = self.first(
            self.by_exact_stem, normalize_exact_title(stem)
        )
        if entry is not None:
            return entry
        entry = self.first(self.by_dat_title, normalize_dat_title(stem))
        if entry is not None:
            return entry
        loose = self.by_loose.get(normalize_loose_title(stem)) or []
        if len(loose) == 1:
            return loose[0]
        if known_crc:
            return self.first(self.by_crc, known_crc.strip().upper())
        return None

    def entries_for_game(
        self,
        game_title: str,
        variant_group: str = "",
        *,
        short_name: str = "",
        region: str = "",
        selected: bool = False,
    ):
        """DAT entries that belong to one logical catalogue game.

        All parts (disc/side/tape) and regional variants of the release family
        are returned so matching can resolve every file of the family. With
        ``selected=True`` only the entries of the chosen release variant are
        returned, which is what part-completeness and size checks need.
        """
        if short_name:
            exact_short = self.by_name.get(short_name, [])
            if exact_short:
                return list(exact_short)
        if not game_title and not variant_group:
            return []
        family = family_key(game_title, variant_group, self.rules)
        candidates = list(self.by_family.get(family, []))
        if not candidates and variant_group:
            # Legacy rows may store a raw clone group instead of the clean
            # family label, so resolve both sides through the family key.
            candidates = list(
                self.by_family.get(
                    family_key("", variant_group, self.rules), []
                )
            )
        if not candidates and game_title:
            candidates = list(
                self.by_release_title.get(
                    normalize_release_title(game_title), []
                )
            )
        if not candidates and game_title:
            candidates = list(self.by_name.get(game_title, []))
        if selected and candidates:
            candidates = selected_family_entries(
                candidates,
                self.rules,
                preferred_region=region or "",
            )
        return candidates

    def match_file(
        self,
        *,
        crc: str = "",
        source_name: str = "",
        variant_group: str = "",
        game_title: str = "",
        extension: str = "",
        short_name: str = "",
    ):
        """Resolve an indexed library file to its DAT entry.

        When the linked catalogue game is known, only its own DAT entries are
        considered. This matters for multi-file arcade sets where different
        games can share a ROM filename or CRC. The file extension/format is
        used as a tie-breaker so equally named entries do not cross formats.
        """
        crc_key = (crc or "").strip().upper()
        stem = Path(source_name or "").stem
        member = normalize_loose_title(stem)
        scope = self.entries_for_game(
            game_title, variant_group, short_name=short_name
        )
        if scope:
            candidates = (
                [entry for entry in scope if entry.crc == crc_key]
                if crc_key
                else []
            )
            if not candidates and member:
                candidates = [
                    entry
                    for entry in scope
                    if normalize_loose_title(entry.stem) == member
                    or normalize_loose_title(entry.name) == member
                ]
            if not candidates:
                candidates = scope
        else:
            candidates = self.by_crc.get(crc_key, []) if crc_key else []
            if not candidates:
                candidates = self.by_loose.get(member, []) if member else []
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        extension = (extension or Path(source_name or "").suffix).lower()
        if extension and not extension.startswith("."):
            extension = f".{extension}"

        def score(entry: DatEntry):
            matches_name = (
                normalize_loose_title(entry.stem) == member
                or normalize_loose_title(entry.name) == member
            )
            matches_format = bool(
                extension
                and Path(entry.rom_name or entry.name).suffix.lower()
                == extension
            )
            return (
                0 if entry.variant_group == (variant_group or "") else 1,
                0 if matches_name else 1,
                0 if matches_format else 1,
            )

        return min(candidates, key=score)

    def match_for_rename(
        self,
        *,
        crc: str = "",
        variant_group: str = "",
        release_title: str = "",
        region: str = "",
        archive_member: str = "",
        game_title: str = "",
    ):
        """Resolve the DAT entry that should name an indexed game file."""
        from apps.games.regions import map_region

        candidates = self.by_crc.get((crc or "").strip().upper(), [])
        if not candidates and variant_group:
            candidates = self.by_variant_group.get(variant_group, [])
        if not candidates:
            candidates = self.by_release_title.get(release_title, [])
        candidates = list(candidates)
        if not candidates:
            return None
        if variant_group:
            matching = [
                entry
                for entry in candidates
                if entry.variant_group == variant_group
            ]
            if matching:
                candidates = matching
        matching = [
            entry for entry in candidates if map_region(entry.region) == region
        ]
        if matching:
            candidates = matching
        if archive_member:
            member = Path(archive_member).name.casefold()
            matching = [
                entry
                for entry in candidates
                if Path(entry.rom_name or entry.name).name.casefold() == member
            ]
            if matching:
                candidates = matching
        matching = [
            entry
            for entry in candidates
            if normalize_release_title(entry.name) == release_title
        ]
        if matching:
            candidates = matching
        return candidates[0]

    def verification_crc_map(self) -> dict[str, tuple[str, str]]:
        result: dict[str, tuple[str, str]] = {}
        for entry in self.entries:
            if entry.crc:
                result.setdefault(
                    entry.crc, (entry.name, entry.variant_group)
                )
        return result

    def entries_for_title(self, title: str) -> list[DatEntry]:
        family = family_key(title, "", self.rules)
        entries = list(self.by_family.get(family, []))
        if entries:
            return entries
        target = normalize_release_title(title)
        if not target:
            return []
        return list(self.by_release_title.get(target, []))


def lookup_crc_entry(dat_files, crc: str, dat_order=None):
    """Targeted CRC lookup used by lazy verification.

    The full index is intentionally not built for folder imports, which only
    need the entry for one CRC at a time.
    """
    from apps.dats.models import DatGame

    key = (crc or "").strip().upper()
    if not key:
        return None
    dat_files = list(dat_files)
    if dat_order is None:
        dat_order = {
            dat_file.pk: index for index, dat_file in enumerate(dat_files)
        }
    rows = DatGame.objects.filter(
        dat__in=dat_files, crc=key
    ).values_list(
        "pk", "dat_id", "name", "rom_name", "variant_group", "region",
        "size", "cloneof",
    )
    best = None
    best_key = None
    for pk, dat_id, name, rom_name, variant_group, region, size, cloneof in rows:
        ordering = (
            dat_order.get(dat_id, len(dat_order)),
            name or "",
            rom_name or "",
            pk,
        )
        if best_key is None or ordering < best_key:
            best_key = ordering
            best = DatEntry(
                name or "",
                rom_name or "",
                variant_group or "",
                crc=key,
                region=region or "",
                size=size,
                pk=pk,
                dat_id=dat_id,
                cloneof=cloneof or "",
            )
    return best


def match_payload_maps(
    stem: str,
    by_full,
    by_name,
    by_loose,
    by_crc,
    known_crc: str = "",
):
    """Backwards-compatible map based payload matching."""
    entry = by_full.get(normalize_exact_title(stem))
    if entry is not None:
        return entry
    entry = by_name.get(normalize_dat_title(stem))
    if entry is not None:
        return entry
    entry = by_loose.get(normalize_loose_title(stem))
    if entry is not None:
        return entry
    if known_crc:
        return by_crc.get(known_crc.strip().upper())
    return None


__all__ = [
    "DatEntry",
    "DatIndex",
    "invalidate_dat_index",
    "lookup_crc_entry",
    "match_payload_maps",
]
