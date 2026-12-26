"""Shared DAT entry index and matching rules.

Every module that needs DAT metadata should resolve it through this index so
clone groups, P/C links, disc/side markers and title normalisation behave the
same in imports, scans, duplicates, renaming, playlists and downloads.

The index returned by :meth:`DatIndex.for_platform` queries the persisted
``DatGame`` rows on demand using indexed columns and bounded in-memory caches.
The old full in-memory maps are built lazily only for backwards-compatible
callers that explicitly inspect ``entries``/``by_*`` attributes.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from django.db.models import Max, Q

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
_CACHE_LIMIT = 256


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


class _InMemoryIndex:
    """Full in-memory maps kept only for legacy attribute access/tests."""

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

    def verification_crc_map(self) -> dict[str, tuple[str, str]]:
        result: dict[str, tuple[str, str]] = {}
        for entry in self.entries:
            if entry.crc:
                result.setdefault(
                    entry.crc, (entry.name, entry.variant_group)
                )
        return result


def _load_full_index(platform, dat_files, rules, include_clones=True):
    """Load every DAT entry into the legacy in-memory index.

    Only used by backwards-compatible ``entries``/``by_*`` accessors; normal
    runtime lookups use targeted database queries in :class:`DatIndex`.
    """
    from apps.dats.models import DatGame
    from apps.dats.parsers import resolve_variant_groups
    from apps.dats.sync import _load_clone_mapping

    if not dat_files:
        return _InMemoryIndex([], [], rules=rules)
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
    return _InMemoryIndex(entries, dat_files, rules=rules)


def _prefix_upper(prefix: str) -> str:
    return f"{prefix}\U0010ffff"


def _title_prefix(value: str) -> str:
    """Raw title prefix before tags, suitable for an indexed range scan."""
    text = (value or "").strip()
    for marker in (" (", " ["):
        index = text.find(marker)
        if index > 0:
            text = text[:index]
    return text.strip()


def _payload_keys(entry: DatEntry) -> tuple[list[str], list[str], list[str]]:
    exact: list[str] = []
    dat_keys: list[str] = []
    loose: list[str] = []
    for value in (entry.name, entry.rom_name):
        if not value:
            continue
        stem = Path(value).stem
        exact.append(normalize_exact_title(stem))
        dat_keys.append(normalize_dat_title(stem))
        loose.append(normalize_loose_title(stem))
    return exact, dat_keys, loose


_ROW_FIELDS = (
    "pk",
    "dat_id",
    "name",
    "rom_name",
    "variant_group",
    "crc",
    "region",
    "size",
    "cloneof",
)
_RS = object()


class DatIndex:
    """Database-backed DAT lookups with bounded per-platform caches."""

    def __init__(
        self, platform=None, dat_files=(), *, include_clones: bool = True
    ):
        self.platform = platform
        self.dat_files = list(dat_files)
        self.include_clones = include_clones
        self.dat_ids = [dat_file.pk for dat_file in self.dat_files]
        self._primary_ids = {
            dat_file.pk
            for dat_file in self.dat_files
            if dat_file.is_primary
        }
        self.rules = (
            CatalogueRules.for_platform(platform)
            if platform is not None
            else CatalogueRules(
                group_variants=True, group_versions=True, priority=()
            )
        )
        self._full = None
        self._crc_cache: OrderedDict[str, tuple[DatEntry, ...]] = OrderedDict()
        self._payload_cache: OrderedDict[
            tuple[str, str], DatEntry | None
        ] = OrderedDict()
        self._game_cache: OrderedDict[tuple, tuple[DatEntry, ...]] = (
            OrderedDict()
        )
        self._title_cache: OrderedDict[str, tuple[DatEntry, ...]] = (
            OrderedDict()
        )
        self._loose_cache: OrderedDict[str, tuple[DatEntry, ...]] = (
            OrderedDict()
        )
        self._rename_cache: OrderedDict[tuple, DatEntry | None] = OrderedDict()
        self._variant_cache: OrderedDict[tuple[int, str], str] = OrderedDict()
        self._parent_cache: dict[tuple[int, str], tuple | None] = {}
        self._has_entries: bool | None = None
        self._max_size: int | None | object = _RS

    @classmethod
    def for_platform(cls, platform, *, include_clones: bool = True):
        dat_files = list(platform.dat_files.order_by("-is_primary", "pk"))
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
        index = cls(platform, dat_files, include_clones=include_clones)
        _INDEX_CACHE[platform.pk] = (signature, index)
        return index

    def _full_index(self):
        if self._full is None:
            self._full = _load_full_index(
                self.platform,
                self.dat_files,
                self.rules,
                include_clones=self.include_clones,
            )
        return self._full

    @property
    def entries(self):
        return self._full_index().entries

    def __getattr__(self, name):
        if name.startswith("by_"):
            return getattr(self._full_index(), name)
        raise AttributeError(name)

    def first(self, mapping: dict[str, list[DatEntry]], key: str):
        values = mapping.get(key) or []
        return values[0] if values else None

    def _base_queryset(self):
        from apps.dats.models import DatGame

        return DatGame.objects.filter(dat_id__in=self.dat_ids)

    @staticmethod
    def _cache_get(cache, key):
        if key not in cache:
            return False, None
        value = cache.pop(key)
        cache[key] = value
        return True, value

    @staticmethod
    def _cache_put(cache, key, value, limit=_CACHE_LIMIT):
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > limit:
            cache.popitem(last=False)

    def _order_key(self, row) -> tuple:
        dat_id, pk = row[1], row[0]
        return (0 if dat_id in self._primary_ids else 1, pk)

    def _parent_row(self, dat_id: int, name: str):
        key = (dat_id, name)
        if key in self._parent_cache:
            return self._parent_cache[key]
        from apps.dats.models import DatGame

        row = (
            DatGame.objects.filter(dat_id=dat_id, name=name)
            .values_list("name", "variant_group", "cloneof")
            .first()
        )
        self._parent_cache[key] = row
        if len(self._parent_cache) > 512:
            self._parent_cache.pop(next(iter(self._parent_cache)))
        return row

    def _resolved_variant(
        self, dat_id: int, name: str, variant_group: str, cloneof: str
    ) -> str:
        if variant_group:
            return variant_group
        cloneof = (cloneof or "").strip()
        if not cloneof:
            return ""
        key = (dat_id, name)
        cached = self._variant_cache.get(key)
        if cached is not None:
            self._variant_cache.move_to_end(key)
            return cached
        current_name = name
        current_cloneof = cloneof
        seen = {current_name}
        group = ""
        while current_cloneof:
            parent = self._parent_row(dat_id, current_cloneof)
            if parent is None:
                group = current_cloneof
                break
            parent_name, parent_vg, parent_cloneof = parent
            if parent_vg:
                group = parent_vg
                break
            if not parent_cloneof:
                group = parent_name
                break
            if parent_name in seen:
                group = parent_name
                break
            seen.add(parent_name)
            current_name = parent_name
            current_cloneof = parent_cloneof
        self._cache_put(self._variant_cache, key, group, limit=2048)
        return group

    def _entry_from_row(self, row) -> DatEntry:
        (
            pk,
            dat_id,
            name,
            rom_name,
            variant_group,
            crc,
            region,
            size,
            cloneof,
        ) = row
        resolved = self._resolved_variant(
            dat_id, name or "", variant_group or "", cloneof or ""
        )
        return DatEntry(
            name=name or "",
            rom_name=rom_name or "",
            variant_group=resolved,
            crc=crc or "",
            region=region or "",
            size=size,
            pk=pk,
            dat_id=dat_id,
            cloneof=cloneof or "",
        )

    def _fetch_rows(self, queryset) -> list[tuple]:
        rows = list(queryset.values_list(*_ROW_FIELDS))
        rows.sort(key=self._order_key)
        return rows

    def _entries_for_rows(self, rows) -> list[DatEntry]:
        return [self._entry_from_row(row) for row in rows]

    def _fetch_entries(self, queryset) -> list[DatEntry]:
        return self._entries_for_rows(self._fetch_rows(queryset))

    def _prefix_rows(self, prefix: str, columns) -> list[tuple]:
        prefix = (prefix or "").strip()
        if not prefix or not self.dat_ids:
            return []
        upper = _prefix_upper(prefix)
        found: dict[tuple[int, int], tuple] = {}
        for dat_id in self.dat_ids:
            base = self._base_queryset().filter(dat_id=dat_id)
            for column in columns:
                for row in base.filter(
                    **{
                        f"{column}__gte": prefix,
                        f"{column}__lt": upper,
                    }
                ).values_list(*_ROW_FIELDS):
                    found.setdefault((row[1], row[0]), row)
        if not found:
            # Case/Unicode differences not covered by the binary range scan.
            query = Q()
            for column in columns:
                query |= Q(**{f"{column}__istartswith": prefix})
            for row in self._base_queryset().filter(query).values_list(
                *_ROW_FIELDS
            ):
                found.setdefault((row[1], row[0]), row)
        rows = list(found.values())
        rows.sort(key=self._order_key)
        return rows

    def _prefix_entries(self, prefix: str, columns) -> list[DatEntry]:
        return self._entries_for_rows(self._prefix_rows(prefix, columns))

    def _crc_entries(self, crc: str) -> tuple[DatEntry, ...]:
        key = (crc or "").strip().upper()
        if not key:
            return ()
        hit, cached = self._cache_get(self._crc_cache, key)
        if hit:
            return cached
        queryset = self._base_queryset().filter(crc=key)
        rows = self._fetch_rows(queryset)
        if not rows:
            rows = self._fetch_rows(
                self._base_queryset().filter(crc__iexact=key)
            )
        entries = tuple(self._entries_for_rows(rows))
        self._cache_put(self._crc_cache, key, entries, limit=1024)
        return entries

    def lookup_crc(self, crc: str) -> DatEntry | None:
        entries = self._crc_entries(crc)
        return entries[0] if entries else None

    def _finalize_entry(self, entry: DatEntry) -> DatEntry:
        if entry.variant_group or entry.cloneof or not entry.name:
            return entry
        from apps.dats.models import DatGame

        if (
            entry.dat_id is not None
            and DatGame.objects.filter(
                dat_id=entry.dat_id, cloneof=entry.name
            ).exists()
        ):
            return DatEntry(
                entry.name,
                entry.rom_name,
                entry.name,
                crc=entry.crc,
                region=entry.region,
                size=entry.size,
                pk=entry.pk,
                dat_id=entry.dat_id,
                cloneof=entry.cloneof,
            )
        return entry

    def match_payload(self, stem: str, known_crc: str = ""):
        """Resolve an imported payload by name first, then CRC."""
        stem = (stem or "").strip()
        crc_key = (known_crc or "").strip().upper()
        cache_key = (stem, crc_key)
        hit, cached = self._cache_get(self._payload_cache, cache_key)
        if hit:
            return cached
        result = None
        if stem:
            candidates = self._prefix_entries(stem, ("name", "rom_name"))
            exact_key = normalize_exact_title(stem)
            dat_key = normalize_dat_title(stem)
            loose_key = normalize_loose_title(stem)
            for entry in candidates:
                exact, dat_keys, _loose = _payload_keys(entry)
                if exact_key in exact:
                    result = entry
                    break
            if result is None:
                for entry in candidates:
                    _exact, dat_keys, _loose = _payload_keys(entry)
                    if dat_key in dat_keys:
                        result = entry
                        break
            if result is None:
                loose_candidates: dict[tuple, DatEntry] = {}
                for entry in candidates:
                    _exact, _dat, loose = _payload_keys(entry)
                    if loose_key in loose:
                        loose_candidates[(entry.dat_id, entry.pk)] = entry
                prefix = _title_prefix(stem)
                if prefix and prefix != stem:
                    for entry in self._prefix_entries(
                        prefix, ("name", "rom_name")
                    ):
                        _exact, _dat, loose = _payload_keys(entry)
                        if loose_key in loose:
                            loose_candidates[(entry.dat_id, entry.pk)] = (
                                entry
                            )
                if len(loose_candidates) == 1:
                    result = next(iter(loose_candidates.values()))
        if result is None and crc_key:
            result = self.lookup_crc(crc_key)
        if result is not None:
            result = self._finalize_entry(result)
        self._cache_put(self._payload_cache, cache_key, result)
        return result

    def loose_entries(self, title: str) -> list[DatEntry]:
        target = normalize_loose_title(title)
        if not target:
            return []
        hit, cached = self._cache_get(self._loose_cache, target)
        if hit:
            return list(cached)
        prefix = _title_prefix(title)
        rows = self._prefix_rows(prefix or title, ("name",))
        entries = tuple(
            entry
            for entry in self._entries_for_rows(rows)
            if normalize_loose_title(entry.name) == target
        )
        self._cache_put(self._loose_cache, target, entries)
        return list(entries)

    def entries_for_game(
        self,
        game_title: str,
        variant_group: str = "",
        *,
        short_name: str = "",
        region: str = "",
        selected: bool = False,
    ):
        """DAT entries that belong to one logical catalogue game."""
        cache_key = (
            game_title or "",
            variant_group or "",
            short_name or "",
            region or "",
            bool(selected),
        )
        hit, cached = self._cache_get(self._game_cache, cache_key)
        if hit:
            return list(cached)
        entries: list[DatEntry] = []
        if short_name:
            rows: list[tuple] = []
            for dat_id in self.dat_ids:
                rows.extend(
                    self._base_queryset()
                    .filter(dat_id=dat_id, name=short_name)
                    .values_list(*_ROW_FIELDS)
                )
            rows.sort(key=self._order_key)
            entries = self._entries_for_rows(rows)
        else:
            candidates: dict[tuple[int, int], DatEntry] = {}
            prefixes = []
            if game_title:
                prefixes.append(_title_prefix(game_title))
            if variant_group:
                prefixes.append(_title_prefix(variant_group))
            for prefix in dict.fromkeys(prefixes):
                if not prefix:
                    continue
                for entry in self._prefix_entries(
                    prefix, ("name", "variant_group")
                ):
                    candidates[(entry.dat_id, entry.pk)] = entry
            ordered = sorted(
                candidates.values(),
                key=lambda entry: (
                    0 if entry.dat_id in self._primary_ids else 1,
                    entry.pk or 0,
                ),
            )
            if ordered:
                target_family = family_key(
                    game_title or "", variant_group or "", self.rules
                )
                entries = [
                    entry
                    for entry in ordered
                    if family_key(
                        entry.name, entry.variant_group, self.rules
                    )
                    == target_family
                ]
                if not entries and variant_group:
                    fallback = family_key(
                        "", variant_group or "", self.rules
                    )
                    entries = [
                        entry
                        for entry in ordered
                        if family_key(
                            entry.name, entry.variant_group, self.rules
                        )
                        == fallback
                    ]
                if not entries and game_title:
                    release = normalize_release_title(game_title)
                    entries = [
                        entry
                        for entry in ordered
                        if normalize_release_title(entry.name) == release
                    ]
                if not entries and game_title:
                    entries = [
                        entry
                        for entry in ordered
                        if entry.name == game_title
                    ]
            elif game_title:
                rows = []
                for dat_id in self.dat_ids:
                    rows.extend(
                        self._base_queryset()
                        .filter(dat_id=dat_id, name=game_title)
                        .values_list(*_ROW_FIELDS)
                    )
                rows.sort(key=self._order_key)
                entries = self._entries_for_rows(rows)
        if selected and entries:
            entries = selected_family_entries(
                entries,
                self.rules,
                preferred_region=region or "",
            )
        result = tuple(entries)
        self._cache_put(self._game_cache, cache_key, result)
        return list(result)

    def entries_for_title(self, title: str) -> list[DatEntry]:
        hit, cached = self._cache_get(self._title_cache, title or "")
        if hit:
            return list(cached)
        rows = self._prefix_rows(_title_prefix(title) or title, ("name",))
        entries = self._entries_for_rows(rows)
        family = family_key(title or "", "", self.rules)
        matched = [
            entry
            for entry in entries
            if family_key(entry.name, entry.variant_group, self.rules)
            == family
        ]
        if not matched:
            target = normalize_release_title(title)
            if target:
                matched = [
                    entry
                    for entry in entries
                    if normalize_release_title(entry.name) == target
                ]
        result = tuple(matched)
        self._cache_put(self._title_cache, title or "", result)
        return list(result)

    def _loose_candidates_for_member(
        self, source_name: str, member: str
    ) -> list[DatEntry]:
        if not member:
            return []
        stem = Path(source_name or "").stem
        prefix = _title_prefix(stem) or _title_prefix(member)
        rows = self._prefix_rows(prefix, ("name", "rom_name"))
        result = []
        for entry in self._entries_for_rows(rows):
            _exact, _dat, loose = _payload_keys(entry)
            if member in loose:
                result.append(entry)
        return result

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
        """Resolve an indexed library file to its DAT entry."""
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
            candidates = (
                list(self._crc_entries(crc_key)) if crc_key else []
            )
            if not candidates:
                candidates = self._loose_candidates_for_member(
                    source_name, member
                )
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

        cache_key = (
            crc or "",
            variant_group or "",
            release_title or "",
            region or "",
            archive_member or "",
            game_title or "",
        )
        hit, cached = self._cache_get(self._rename_cache, cache_key)
        if hit:
            return cached
        crc_key = (crc or "").strip().upper()
        candidates = list(self._crc_entries(crc_key)) if crc_key else []
        if not candidates and variant_group:
            candidates = self._fetch_entries(
                self._base_queryset().filter(variant_group=variant_group)
            )
        if not candidates and release_title:
            prefix = _title_prefix(game_title or release_title)
            if prefix:
                release_candidates = self._prefix_entries(prefix, ("name",))
                candidates = [
                    entry
                    for entry in release_candidates
                    if normalize_release_title(entry.name)
                    == release_title
                ]
        if not candidates:
            self._cache_put(self._rename_cache, cache_key, None)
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
            entry
            for entry in candidates
            if map_region(entry.region) == region
        ]
        if matching:
            candidates = matching
        if archive_member:
            member = Path(archive_member).name.casefold()
            matching = [
                entry
                for entry in candidates
                if Path(entry.rom_name or entry.name).name.casefold()
                == member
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
        result = candidates[0]
        self._cache_put(self._rename_cache, cache_key, result)
        return result

    def has_entries(self) -> bool:
        if self._has_entries is None:
            self._has_entries = bool(self.dat_ids) and (
                self._base_queryset().exists()
            )
        return self._has_entries

    def max_entry_size(self) -> int | None:
        if self._max_size is _RS:
            value = self._base_queryset().aggregate(value=Max("size"))[
                "value"
            ]
            self._max_size = value
        return self._max_size  # type: ignore[return-value]

    def verification_crc_map(self) -> dict[str, tuple[str, str]]:
        result: dict[str, tuple[str, str]] = {}
        if not self.dat_ids:
            return result
        rows = (
            self._base_queryset()
            .exclude(crc="")
            .order_by("-dat__is_primary", "pk")
            .values_list("crc", "name", "variant_group")
        )
        for crc, name, variant_group in rows.iterator():
            key = (crc or "").strip().upper()
            if key:
                result.setdefault(key, (name or "", variant_group or ""))
        return result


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
