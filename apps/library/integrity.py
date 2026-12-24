"""Resumable full library verification against the cached DATs."""

from __future__ import annotations

import shutil
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.db.models import Count
from django.utils import timezone

from apps.core.models import IntegrityIssue, IntegrityScan
from apps.dats.mame_source import is_mame_platform
from apps.dats.models import DatGame
from apps.games.models import Game
from apps.library.models import GameFile, GameFileMember
from apps.library.verification import DatVerifier, sync_game_file_members


class IntegrityError(Exception):
    """An integrity action could not be completed."""


def _platform_for(game_file: GameFile):
    if game_file.game_id and game_file.game and game_file.game.platform_id:
        return game_file.game.platform
    return game_file.root.platform


def _record_issue(
    pending: list[IntegrityIssue],
    *,
    scan,
    kind: str,
    platform,
    game=None,
    game_file=None,
    path: str = "",
    detail: str = "",
    metadata: dict | None = None,
) -> None:
    pending.append(
        IntegrityIssue(
            scan=scan,
            kind=kind,
            platform=platform,
            game=game,
            game_file=game_file,
            path=path,
            detail=detail[:2000],
            metadata=metadata or {},
        )
    )


def issue_counts(scan: IntegrityScan) -> dict:
    counts = {
        row["kind"]: row["total"]
        for row in scan.issues.values("kind").annotate(total=Count("id"))
    }
    counts["total"] = scan.issues.count()
    counts["open"] = scan.issues.filter(
        status=IntegrityIssue.Status.OPEN
    ).count()
    return counts


def _arcade_issue_metadata(result, platform) -> dict:
    counts = Counter(member.status for member in result.members)
    data = {
        "arcade": True,
        "mame_version": getattr(platform, "mame_version", "") or "",
        "set_layout": getattr(platform, "set_layout", "") or "",
        "unknown_machine": bool(
            getattr(result, "arcade_unknown_machine", False)
        ),
        "members": dict(counts),
    }
    member_keys = {
        "missing": GameFileMember.Status.MISSING,
        "extra": GameFileMember.Status.EXTRA,
        "hash_mismatch": GameFileMember.Status.HASH_MISMATCH,
        "size_mismatch": GameFileMember.Status.SIZE_MISMATCH,
        "unknown": GameFileMember.Status.UNKNOWN,
    }
    for key, status in member_keys.items():
        data[key] = [
            {
                "name": member.name,
                "rom_name": member.name,
                "status": member.status,
                "detail": member.detail,
                "expected_size": member.expected_size,
                "actual_size": member.actual_size,
                "crc": member.expected_crc32,
                "sha1": member.expected_sha1,
                "actual_crc": member.actual_crc32,
                "actual_sha1": member.actual_sha1,
            }
            for member in result.members
            if member.status == status
        ]
    return data


def _checkpoint(scan, pending_issues, pending_updates, processed, last_id):
    if pending_issues:
        IntegrityIssue.objects.bulk_create(pending_issues, batch_size=500)
        pending_issues.clear()
    if pending_updates:
        GameFile.objects.bulk_update(
            pending_updates,
            [
                "crc32",
                "archive_member",
                "validation",
                "validation_note",
                "validated_at",
            ],
            batch_size=500,
        )
        for game_file in pending_updates:
            result = getattr(game_file, "_member_result", None)
            if result is not None:
                sync_game_file_members(game_file, result)
        pending_updates.clear()
    scan.last_file_id = last_id
    scan.progress_current = processed
    scan.counts = issue_counts(scan)
    scan.save(
        update_fields=[
            "last_file_id",
            "progress_current",
            "counts",
            "updated_at",
        ]
    )


def _duplicate_issues(scan: IntegrityScan) -> None:
    IntegrityIssue.objects.filter(
        scan=scan, kind=IntegrityIssue.Kind.DUPLICATE
    ).delete()
    groups = (
        GameFile.objects.exclude(ignored=True)
        .exclude(crc32="")
        .values("crc32", "root__platform_id")
        .annotate(total=Count("id"))
        .filter(total__gt=1)
    )
    pending = []
    for group in groups:
        files = list(
            GameFile.objects.filter(
                crc32=group["crc32"],
                root__platform_id=group["root__platform_id"],
                ignored=False,
            )
            .select_related("game__platform", "root__platform")
            .order_by("pk")
        )
        if len(files) < 2:
            continue
        paths = [game_file.relative_path for game_file in files]
        for duplicate in files[1:]:
            platform = _platform_for(duplicate)
            _record_issue(
                pending,
                scan=scan,
                kind=IntegrityIssue.Kind.DUPLICATE,
                platform=platform,
                game=duplicate.game,
                game_file=duplicate,
                path=duplicate.relative_path,
                detail=(
                    "The same CRC appears in more than one file: "
                    + ", ".join(paths[:8])
                ),
                metadata={"crc": group["crc32"], "files": paths[:50]},
            )
    if pending:
        IntegrityIssue.objects.bulk_create(pending, batch_size=500)


def _missing_issues(scan: IntegrityScan) -> None:
    IntegrityIssue.objects.filter(
        scan=scan, kind=IntegrityIssue.Kind.MISSING
    ).delete()
    actual: dict[int, set[str]] = {}
    for game_id, crc in (
        GameFile.objects.exclude(game__isnull=True)
        .exclude(ignored=True)
        .values_list("game_id", "crc32")
    ):
        if crc:
            actual.setdefault(game_id, set()).add(crc.upper())
    games = {
        game.pk: game
        for game in Game.objects.filter(pk__in=actual.keys()).select_related(
            "platform"
        )
    }
    # Arcade sets store every expected ROM inside one verified ZIP, so their
    # missing members come from GameFileMember instead of the per-title CRC
    # comparison used by multi-file flat ROM sets.
    games = {
        game_id: game
        for game_id, game in games.items()
        if not is_mame_platform(game.platform)
    }
    actual = {
        game_id: crcs for game_id, crcs in actual.items() if game_id in games
    }
    pending = []
    if actual:
        expected: dict[tuple[int, str], dict[str, list[str]]] = {}
        platform_ids = {game.platform_id for game in games.values()}
        titles = {game.title for game in games.values()}
        rows = DatGame.objects.filter(
            dat__platform_id__in=platform_ids, name__in=titles
        ).values("dat__platform_id", "name", "crc", "rom_name")
        for row in rows:
            crc = (row["crc"] or "").upper()
            if not crc:
                continue
            key = (row["dat__platform_id"], row["name"])
            expected.setdefault(key, {}).setdefault(crc, []).append(
                row["rom_name"]
            )
        for game_id, crcs in actual.items():
            game = games.get(game_id)
            if game is None:
                continue
            expected_rows = expected.get((game.platform_id, game.title), {})
            missing = set(expected_rows) - crcs
            if not missing:
                continue
            _record_issue(
                pending,
                scan=scan,
                kind=IntegrityIssue.Kind.MISSING,
                platform=game.platform,
                game=game,
                detail=(
                    "The game is missing "
                    f"{len(missing)} expected DAT file(s)."
                ),
                metadata={
                    "missing": [
                        {
                            "crc": crc,
                            "rom_name": (expected_rows[crc] or [""])[0],
                        }
                        for crc in sorted(missing)
                    ]
                },
            )

    grouped_members: dict[int, list[GameFileMember]] = {}
    arcade_missing = (
        GameFileMember.objects.filter(
            status=GameFileMember.Status.MISSING,
            game_file__ignored=False,
            game_file__game__isnull=False,
        )
        .select_related(
            "game_file__game__platform",
            "game_file__root__platform",
            "game_file__root",
        )
        .order_by("game_file_id", "name")
    )
    for member in arcade_missing.iterator(chunk_size=500):
        grouped_members.setdefault(member.game_file_id, []).append(member)
    for members in grouped_members.values():
        game_file = members[0].game_file
        platform = _platform_for(game_file)
        if platform is None or not is_mame_platform(platform):
            continue
        _record_issue(
            pending,
            scan=scan,
            kind=IntegrityIssue.Kind.MISSING,
            platform=platform,
            game=game_file.game,
            game_file=game_file,
            path=game_file.relative_path,
            detail=(
                f"MAME set is missing {len(members)} required member(s)."
            ),
            metadata={
                "missing": [
                    {
                        "name": member.name,
                        "rom_name": member.name,
                        "crc": member.expected_crc32,
                        "sha1": member.expected_sha1,
                    }
                    for member in members
                ]
            },
        )

    # A missing Arcade CHD is not represented by any GameFile row, so check
    # required disks for every linked Arcade game that already has files.
    from apps.dats.mame_sets import MameSetResolver, normalize_set_layout
    from apps.dats.models import DatFile
    from apps.platforms.models import Platform

    for platform in Platform.objects.filter(slug="arcade"):
        dat_file = DatFile.objects.filter(
            platform=platform, is_primary=True
        ).first()
        if dat_file is None:
            continue
        try:
            layout = normalize_set_layout(
                getattr(platform, "set_layout", "non-merged")
            )
        except ValueError:
            layout = "non-merged"
        resolver = MameSetResolver.from_dat_file(dat_file)
        arcade_games = (
            Game.objects.filter(
                platform=platform,
                files__isnull=False,
            )
            .exclude(short_name="")
            .distinct()
            .only("pk", "short_name", "title", "platform_id")
        )
        for game in arcade_games:
            try:
                definition = resolver.definition(
                    game.short_name, layout=layout
                )
            except (KeyError, ValueError):
                definition = None
            required = (
                [
                    disk
                    for disk in definition.disks
                    if disk.required
                ]
                if definition is not None
                else []
            )
            if required:
                valid_disks = set(
                    GameFileMember.objects.filter(
                        game_file__game=game,
                        game_file__ignored=False,
                        status=GameFileMember.Status.VALID,
                    ).values_list("name", flat=True)
                )
                missing = [
                    disk
                    for disk in required
                    if disk.name not in valid_disks
                ]
                if missing:
                    _record_issue(
                        pending,
                        scan=scan,
                        kind=IntegrityIssue.Kind.MISSING,
                        platform=platform,
                        game=game,
                        detail=(
                            f"MAME set is missing {len(missing)} required "
                            "CHD disk image(s)."
                        ),
                        metadata={
                            "arcade": True,
                            "mame_version": getattr(
                                platform, "mame_version", ""
                            )
                            or "",
                            "set_layout": layout,
                            "missing": [
                                {
                                    "name": disk.name,
                                    "rom_name": disk.name,
                                    "file": f"{disk.name}.chd",
                                    "sha1": disk.sha1,
                                }
                                for disk in missing
                            ],
                        },
                    )
            sample_set, sample_names = resolver.sample_set(
                game.short_name
            )
            if (
                sample_names
                and (not sample_set or sample_set == game.short_name)
            ):
                valid_samples = {
                    name.casefold()
                    for name in GameFileMember.objects.filter(
                        game_file__game=game,
                        game_file__ignored=False,
                        expected_state="sample",
                        status=GameFileMember.Status.VALID,
                    ).values_list("name", flat=True)
                }
                missing_samples = [
                    name
                    for name in sample_names
                    if name.casefold() not in valid_samples
                ]
                if missing_samples:
                    _record_issue(
                        pending,
                        scan=scan,
                        kind=IntegrityIssue.Kind.MISSING,
                        platform=platform,
                        game=game,
                        detail=(
                            f"MAME set is missing "
                            f"{len(missing_samples)} required sample "
                            "file(s)."
                        ),
                        metadata={
                            "arcade": True,
                            "samples": True,
                            "sample_set": sample_set,
                            "mame_version": getattr(
                                platform, "mame_version", ""
                            )
                            or "",
                            "set_layout": layout,
                            "missing": [
                                {
                                    "name": name,
                                    "rom_name": f"{name}.wav",
                                    "file": (
                                        f"samples/{sample_set}.zip"
                                    ),
                                }
                                for name in missing_samples
                            ],
                        },
                    )
    if pending:
        IntegrityIssue.objects.bulk_create(pending, batch_size=500)


def run_integrity_scan(scan_id: int, *, progress=None, cancel_check=None):
    """Verify every indexed file, resuming from the stored checkpoint."""
    scan = IntegrityScan.objects.get(pk=scan_id)
    if scan.status == IntegrityScan.Status.COMPLETED:
        return scan
    scan.status = IntegrityScan.Status.RUNNING
    scan.message = "Reading and verifying library files…"
    scan.finished_at = None
    scan.save(update_fields=["status", "message", "finished_at", "updated_at"])

    total = GameFile.objects.exclude(ignored=True).count()
    scan.progress_total = total
    scan.save(update_fields=["progress_total", "updated_at"])
    if progress is not None:
        progress.set_total(total)
        if scan.progress_current:
            progress.advance(scan.progress_current)

    verifiers = {}
    pending_issues: list[IntegrityIssue] = []
    pending_updates: list[GameFile] = []
    processed = scan.progress_current
    last_id = scan.last_file_id
    checkpoint_every = int(
        getattr(settings, "PRESERVARR_INTEGRITY_CHECKPOINT_INTERVAL", 100)
    )
    queryset = (
        GameFile.objects.exclude(ignored=True)
        .select_related("game__platform", "root__platform")
        .order_by("pk")
    )
    try:
        for game_file in queryset.iterator(chunk_size=500):
            if game_file.pk <= scan.last_file_id:
                continue
            if cancel_check is not None and cancel_check():
                _checkpoint(
                    scan,
                    pending_issues,
                    pending_updates,
                    processed,
                    last_id,
                )
                scan.status = IntegrityScan.Status.CANCELLED
                scan.message = "The integrity scan was cancelled."
                scan.finished_at = timezone.now()
                scan.save(
                    update_fields=[
                        "status",
                        "message",
                        "finished_at",
                        "updated_at",
                    ]
                )
                return scan

            platform = _platform_for(game_file)
            verifier = None
            if platform is not None:
                if platform.pk not in verifiers:
                    verifiers[platform.pk] = (
                        DatVerifier(platform)
                        if getattr(platform, "dat_file", None)
                        else False
                    )
                verifier = verifiers[platform.pk]
            path = game_file.full_path
            if not path.is_file():
                _record_issue(
                    pending_issues,
                    scan=scan,
                    kind=IntegrityIssue.Kind.CORRUPT,
                    platform=platform,
                    game=game_file.game,
                    game_file=game_file,
                    path=game_file.relative_path,
                    detail="The file is missing from disk.",
                )
            elif verifier:
                result = verifier.verify(path, path.suffix)
                game_file.crc32 = result.crc32.upper()
                game_file.archive_member = result.archive_member
                game_file.validation = result.validation
                game_file.validation_note = result.note
                game_file.validated_at = timezone.now()
                game_file._member_result = result
                pending_updates.append(game_file)
                if result.validation == GameFile.Validation.INVALID:
                    metadata = {"crc": result.crc32.upper()}
                    if getattr(result, "arcade_set", False):
                        metadata.update(
                            _arcade_issue_metadata(result, platform)
                        )
                    _record_issue(
                        pending_issues,
                        scan=scan,
                        kind=IntegrityIssue.Kind.CORRUPT,
                        platform=platform,
                        game=game_file.game,
                        game_file=game_file,
                        path=game_file.relative_path,
                        detail=result.note,
                        metadata=metadata,
                    )
                elif (
                    result.validation == GameFile.Validation.VALID
                    and game_file.game_id is None
                ):
                    _record_issue(
                        pending_issues,
                        scan=scan,
                        kind=IntegrityIssue.Kind.UNEXPECTED,
                        platform=platform,
                        game=None,
                        game_file=game_file,
                        path=game_file.relative_path,
                        detail=(
                            "The file matches the DAT but is not linked to "
                            "a game."
                        ),
                        metadata={"crc": result.crc32.upper()},
                    )
                elif (
                    result.validation == GameFile.Validation.VALID
                    and game_file.game
                    and result.dat_entry_name
                    and result.dat_entry_name
                    != (
                        game_file.game.short_name
                        if is_mame_platform(platform)
                        and game_file.game.short_name
                        else game_file.game.title
                    )
                ):
                    _record_issue(
                        pending_issues,
                        scan=scan,
                        kind=IntegrityIssue.Kind.MISNAMED,
                        platform=platform,
                        game=game_file.game,
                        game_file=game_file,
                        path=game_file.relative_path,
                        detail=(
                            "The file contains "
                            f"“{result.dat_entry_name}” but is linked to "
                            f"“{game_file.game.title}”."
                        ),
                        metadata={
                            "crc": result.crc32.upper(),
                            "dat_entry": result.dat_entry_name,
                        },
                    )
            elif game_file.game_id is None:
                _record_issue(
                    pending_issues,
                    scan=scan,
                    kind=IntegrityIssue.Kind.UNEXPECTED,
                    platform=platform,
                    game=None,
                    game_file=game_file,
                    path=game_file.relative_path,
                    detail="The file is not linked to a game.",
                )
            processed += 1
            last_id = game_file.pk
            if progress is not None:
                progress.advance()
            if processed % checkpoint_every == 0:
                _checkpoint(
                    scan,
                    pending_issues,
                    pending_updates,
                    processed,
                    last_id,
                )

        _checkpoint(
            scan, pending_issues, pending_updates, processed, last_id
        )
        scan.message = "Checking duplicates and missing expected files…"
        scan.save(update_fields=["message", "updated_at"])
        _duplicate_issues(scan)
        _missing_issues(scan)
        scan.progress_current = total
        scan.progress_total = total
        scan.counts = issue_counts(scan)
        scan.status = IntegrityScan.Status.COMPLETED
        scan.message = "Integrity scan completed."
        scan.finished_at = timezone.now()
        scan.save(
            update_fields=[
                "progress_current",
                "progress_total",
                "counts",
                "status",
                "message",
                "finished_at",
                "updated_at",
            ]
        )
        return scan
    except Exception as exc:
        _checkpoint(
            scan, pending_issues, pending_updates, processed, last_id
        )
        scan.status = IntegrityScan.Status.FAILED
        scan.message = f"The integrity scan failed: {exc}"
        scan.finished_at = timezone.now()
        scan.counts = issue_counts(scan)
        scan.save(
            update_fields=[
                "status",
                "message",
                "finished_at",
                "counts",
                "updated_at",
            ]
        )
        raise


def _safe_relative(value: str) -> Path:
    path = Path(value)
    if path.is_absolute() or any(part == ".." for part in path.parts):
        raise IntegrityError("The file path is not safe to quarantine.")
    return path


def quarantine_issue(issue: IntegrityIssue) -> str:
    """Move the file behind an issue into the quarantine folder."""
    if issue.status != IntegrityIssue.Status.OPEN:
        raise IntegrityError("This issue has already been handled.")
    game_file = issue.game_file
    if game_file is None:
        raise IntegrityError("There is no file to quarantine for this issue.")
    source = game_file.full_path
    if not source.is_file():
        raise IntegrityError("The file no longer exists on disk.")
    relative = _safe_relative(game_file.relative_path)
    root = (
        Path(settings.PRESERVARR_INTEGRITY_QUARANTINE_DIR)
        / str(issue.scan_id)
        / str(game_file.root_id)
    )
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    counter = 2
    while destination.exists():
        destination = (
            root
            / relative.with_name(f"{relative.stem}-{counter}{relative.suffix}")
        )
        counter += 1
    game = game_file.game
    game_id = game_file.game_id
    shutil.move(str(source), str(destination))
    game_file.delete()
    if game is not None and not GameFile.objects.filter(game=game).exists():
        Game.objects.filter(
            pk=game.pk, status=Game.Status.OWNED
        ).update(status=Game.Status.MISSING)
    if game_id:
        from apps.library.completion import refresh_games_completion

        refresh_games_completion({game_id})
    issue.game_file = None
    metadata = dict(issue.metadata or {})
    metadata["quarantine_path"] = str(destination)
    issue.metadata = metadata
    issue.status = IntegrityIssue.Status.QUARANTINED
    issue.resolved_at = timezone.now()
    issue.save(update_fields=["metadata", "status", "resolved_at"])
    return str(destination)


def ignore_issue(issue: IntegrityIssue) -> None:
    if issue.status == IntegrityIssue.Status.QUARANTINED:
        raise IntegrityError("A quarantined file cannot be ignored.")
    issue.status = IntegrityIssue.Status.IGNORED
    issue.resolved_at = timezone.now()
    issue.save(update_fields=["status", "resolved_at"])
