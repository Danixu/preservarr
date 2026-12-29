import errno
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AppSetting, BackgroundJob, Notification
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.library.services import normalize_title, scan_root
from apps.platforms.models import Platform


@override_settings(PRESERVARR_FETCH_COVERS=False)
class ScanServiceTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.create(
            name="Super Nintendo", extensions=".sfc,.smc"
        )
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.root = RootFolder.objects.create(
            path=self.tmp.name, platform=self.platform
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_title_strips_tags(self):
        self.assertEqual(
            normalize_title("Super Mario World (USA) [Rev 1]"), "super mario world"
        )

    def test_scan_indexes_and_matches_files(self):
        rom = Path(self.tmp.name) / "Super Mario World (USA).sfc"
        rom.write_bytes(b"demo-rom-data" * 100)
        ignored = Path(self.tmp.name) / "notes.txt"
        ignored.write_text("not a rom")

        scan = scan_root(self.root, compute_hashes=True)

        self.assertEqual(scan.status, LibraryScan.Status.COMPLETED)
        self.assertEqual(scan.files_found, 1)
        self.assertEqual(scan.files_imported, 1)
        self.assertEqual(GameFile.objects.count(), 1)
        game_file = GameFile.objects.get()
        self.assertEqual(game_file.game, self.game)
        self.assertEqual(game_file.extension, ".sfc")
        self.assertTrue(game_file.crc32)
        from apps.core.models import SearchDocument

        self.assertTrue(
            SearchDocument.objects.filter(
                kind=SearchDocument.KIND_FILE,
                object_id=game_file.pk,
            ).exists()
        )
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.OWNED)
        self.assertTrue(HistoryEvent.objects.filter(event_type="scanned").exists())

    def test_incremental_scan_skips_unchanged_files(self):
        rom = Path(self.tmp.name) / "Super Mario World (USA).sfc"
        original = b"demo-rom-data" * 100
        rom.write_bytes(original)
        scan_root(self.root)
        game_file = GameFile.objects.get()
        old = timezone.now() - timedelta(days=1)
        GameFile.objects.filter(pk=game_file.pk).update(
            crc32="deadbeef", validated_at=old
        )

        # Same path and same size: the scanner must not read the file again.
        rom.write_bytes(b"x" * len(original))
        scan = scan_root(self.root)

        game_file.refresh_from_db()
        self.assertEqual(scan.files_found, 1)
        self.assertEqual(scan.files_imported, 0)
        self.assertEqual(game_file.crc32, "deadbeef")
        self.assertEqual(game_file.validated_at, old)

    def test_full_scan_reverifies_unchanged_files(self):
        rom = Path(self.tmp.name) / "Super Mario World (USA).sfc"
        rom.write_bytes(b"demo-rom-data" * 100)
        scan_root(self.root)
        game_file = GameFile.objects.get()
        old = timezone.now() - timedelta(days=1)
        GameFile.objects.filter(pk=game_file.pk).update(
            crc32="deadbeef", validated_at=old
        )

        scan_root(self.root, full=True)

        game_file.refresh_from_db()
        self.assertNotEqual(game_file.crc32, "deadbeef")
        self.assertGreater(game_file.validated_at, old)

    def test_incremental_scan_rechecks_files_whose_size_changed(self):
        rom = Path(self.tmp.name) / "Super Mario World (USA).sfc"
        rom.write_bytes(b"a" * 100)
        scan_root(self.root)
        game_file = GameFile.objects.get()
        old = timezone.now() - timedelta(days=1)
        GameFile.objects.filter(pk=game_file.pk).update(
            crc32="deadbeef", validated_at=old
        )

        rom.write_bytes(b"a" * 200)
        scan_root(self.root)

        game_file.refresh_from_db()
        self.assertNotEqual(game_file.crc32, "deadbeef")
        self.assertGreater(game_file.validated_at, old)

    def test_scan_preserves_the_ignored_flag(self):
        rom = Path(self.tmp.name) / "Completely Unknown.sfc"
        rom.write_bytes(b"unknown-rom-data" * 100)
        scan_root(self.root)
        game_file = GameFile.objects.get()
        game_file.ignored = True
        game_file.save(update_fields=["ignored"])

        scan_root(self.root)

        game_file.refresh_from_db()
        self.assertTrue(game_file.ignored)

    def test_scan_matches_distinct_releases_to_their_own_game(self):
        retro = Game.objects.create(
            title="10-Yard Fight (USA) (Retro-Bit Generations)",
            platform=self.platform,
        )
        europe = Game.objects.create(
            title="10-Yard Fight (USA, Europe)",
            platform=self.platform,
        )
        rom = Path(self.tmp.name) / "10-Yard Fight (USA, Europe).sfc"
        rom.write_bytes(b"demo-rom-data" * 100)

        scan_root(self.root)

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.game, europe)
        europe.refresh_from_db()
        retro.refresh_from_db()
        self.assertEqual(europe.status, Game.Status.OWNED)
        self.assertEqual(retro.status, Game.Status.MISSING)

    def test_scan_resets_owned_games_without_files(self):
        self.game.status = Game.Status.OWNED
        self.game.save(update_fields=["status"])

        scan_root(self.root)

        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.MISSING)

    def test_cancelled_scan_does_not_remove_indexed_files(self):
        rom = Path(self.tmp.name) / "Super Mario World (USA).sfc"
        rom.write_bytes(b"demo-rom-data" * 100)
        scan_root(self.root)
        self.assertEqual(GameFile.objects.count(), 1)

        scan = scan_root(self.root, cancel_check=lambda: True)

        self.assertEqual(scan.status, LibraryScan.Status.CANCELLED)
        self.assertEqual(scan.files_found, 0)
        self.assertEqual(GameFile.objects.count(), 1)

    def test_scan_removes_files_that_disappeared(self):
        rom = Path(self.tmp.name) / "Super Mario World (USA).sfc"
        rom.write_bytes(b"demo-rom-data" * 100)
        scan_root(self.root)
        self.assertEqual(GameFile.objects.count(), 1)

        rom.unlink()
        scan = scan_root(self.root)

        self.assertEqual(scan.files_found, 0)
        self.assertEqual(scan.files_removed, 1)
        self.assertEqual(GameFile.objects.count(), 0)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.MISSING)
        self.assertFalse(self.game.monitored)
        self.assertIn("1 removed", scan.message)

    def test_scan_keeps_game_imported_if_another_file_remains(self):
        folder = Path(self.tmp.name) / "discs"
        folder.mkdir()
        first = folder / "Super Mario World (Disc 1).sfc"
        second = folder / "Super Mario World (Disc 2).sfc"
        first.write_bytes(b"data" * 100)
        second.write_bytes(b"data" * 100)
        scan_root(self.root)
        self.assertEqual(GameFile.objects.count(), 2)

        first.unlink()
        scan = scan_root(self.root)

        self.game.refresh_from_db()
        self.assertEqual(scan.files_removed, 1)
        self.assertEqual(GameFile.objects.count(), 1)
        self.assertEqual(self.game.status, Game.Status.OWNED)

    @patch("apps.library.management.commands.scan_library.scan_root")
    def test_recent_scan_is_skipped_by_due_mode(self, scan):
        LibraryScan.objects.create(
            root=self.root,
            status=LibraryScan.Status.COMPLETED,
            finished_at=timezone.now(),
        )

        call_command("scan_library", "--due")

        scan.assert_not_called()

    def test_scan_missing_folder_marks_failure(self):
        self.root.path = str(Path(self.tmp.name) / "missing")
        self.root.save()
        scan = scan_root(self.root)
        self.assertEqual(scan.status, LibraryScan.Status.FAILED)
        self.root.refresh_from_db()
        self.assertFalse(self.root.accessible)


class DestinationFolderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret", is_staff=True
        )
        self.client.force_login(self.user)
        self.tmp = tempfile.TemporaryDirectory()
        app_settings = AppSetting.get_solo()
        app_settings.library_path = self.tmp.name
        app_settings.save(update_fields=["library_path"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_settings_path_creates_platform_root(self):
        platform = Platform.objects.get(slug="arcade")
        platform.managed = True
        platform.save(update_fields=["managed"])

        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": self.tmp.name,
                "language": "en",
                "theme": "dark",
                "log_level": "info",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        root = RootFolder.objects.get(platform=platform)
        self.assertEqual(root.path, str(Path(self.tmp.name) / "arcade"))

    def test_platform_folder_name_moves_root(self):
        platform = Platform.objects.get(slug="snes")
        platform.managed = True
        platform.save(update_fields=["managed"])
        root = RootFolder.objects.create(
            path=str(Path(self.tmp.name) / "snes"), platform=platform
        )

        response = self.client.post(
            reverse("platforms:edit", args=[platform.pk]),
            {
                "folder_name": "super-nintendo",
                "extensions": ".sfc,.smc",
                "monitored": "on",
            },
        )

        self.assertRedirects(
            response, reverse("platforms:detail", args=[platform.pk])
        )
        platform.refresh_from_db()
        root.refresh_from_db()
        self.assertEqual(platform.folder_name, "super-nintendo")
        self.assertEqual(root.path, str(Path(self.tmp.name) / "super-nintendo"))

    def test_enabling_platform_creates_root(self):
        platform = Platform.objects.filter(managed=False).first()
        self.assertFalse(platform.managed)

        response = self.client.post(reverse("platforms:enable", args=[platform.pk]))

        self.assertEqual(response.status_code, 302)
        self.assertTrue(RootFolder.objects.filter(platform=platform).exists())


class ScanJobTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="scanner", password="secret"
        )
        self.platform = Platform.objects.get(slug="snes")
        self.job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SCAN,
            platform=self.platform,
            user=self.user,
        )

    @patch("apps.core.tasks.start_cover_update")
    @patch("apps.library.services.scan_platform")
    def test_worker_updates_job_and_notifies(
        self, scan_platform, start_cover_update
    ):
        from apps.core.tasks import _run_library_scan

        scan_platform.return_value = {
            "roots": 1,
            "files_found": 10,
            "files_imported": 3,
            "files_removed": 2,
            "failed": 0,
        }

        _run_library_scan(self.job.pk)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, BackgroundJob.Status.SUCCESS)
        self.assertIn("10 files indexed", self.job.message)
        self.assertIn("2 removed", self.job.message)
        self.assertTrue(
            Notification.objects.filter(
                user=self.user, title__contains="Library scan finished"
            ).exists()
        )
        # Covers are a separate job so they cannot keep the scan running.
        self.assertFalse(scan_platform.call_args.kwargs["fetch_covers"])
        start_cover_update.assert_called_once_with(
            self.platform, self.user, only_missing=True
        )

    @patch("apps.core.tasks.start_cover_update")
    @patch("apps.library.services.scan_platform")
    def test_worker_passes_full_scan_flag(
        self, scan_platform, start_cover_update
    ):
        from apps.core.tasks import _run_library_scan

        self.job.data = {"full": True}
        self.job.save(update_fields=["data"])
        scan_platform.return_value = {
            "roots": 1,
            "files_found": 10,
            "files_imported": 0,
            "files_removed": 0,
            "failed": 0,
        }

        _run_library_scan(self.job.pk)

        self.assertTrue(scan_platform.call_args.kwargs["full"])
        self.assertTrue(self.job.data["full"])

    def test_full_scan_job_stores_the_mode(self):
        from apps.core.tasks import start_library_scan

        self.job.delete()
        job, started = start_library_scan(
            self.platform, self.user, full=True
        )

        self.assertTrue(started)
        self.assertTrue(job.data["full"])
        self.assertTrue(
            BackgroundJob.objects.filter(
                pk=job.pk, data__full=True
            ).exists()
        )


@override_settings(PRESERVARR_FETCH_COVERS=False)
class CompressedFormatScanTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_dir = Path(self.tmp.name)

    def scan_platform(self, platform, game_title, file_name):
        from apps.library.services import scan_root

        game = Game.objects.create(title=game_title, platform=platform)
        root = RootFolder.objects.create(path=str(self.root_dir), platform=platform)
        (self.root_dir / file_name).write_bytes(b"rom-data" * 20)
        scan = scan_root(root)
        return scan, game

    def test_zip_roms_are_indexed_for_cartridge_platforms(self):
        platform = Platform.objects.create(
            name="Archive NES", extensions=".nes,.unf,.fds"
        )

        scan, game = self.scan_platform(
            platform, "Super Mario Bros. (USA)", "Super Mario Bros. (USA).zip"
        )

        self.assertEqual(scan.files_found, 1)
        self.assertEqual(GameFile.objects.get().game, game)

    def test_chd_is_ignored_for_cartridge_platforms(self):
        platform = Platform.objects.create(
            name="Archive SNES", extensions=".sfc,.smc"
        )

        scan, _game = self.scan_platform(
            platform, "Super Mario World (USA)", "Super Mario World (USA).chd"
        )

        self.assertEqual(scan.files_found, 0)
        self.assertFalse(GameFile.objects.exists())

    def test_chd_is_indexed_for_disc_platforms(self):
        platform = Platform.objects.create(
            name="Archive PlayStation", extensions=".cue,.bin,.iso"
        )

        scan, game = self.scan_platform(
            platform,
            "Final Fantasy VII (USA) (Disc 1)",
            "Final Fantasy VII (USA) (Disc 1).chd",
        )

        self.assertEqual(scan.files_found, 1)
        self.assertEqual(GameFile.objects.get().game, game)

    def test_zso_is_indexed_for_iso_platforms(self):
        platform = Platform.objects.create(
            name="Archive PSP", extensions=".iso,.cso,.chd"
        )

        scan, game = self.scan_platform(
            platform,
            "Wipeout Pure (USA)",
            "Wipeout Pure (USA).zso",
        )

        self.assertEqual(scan.files_found, 1)
        self.assertEqual(GameFile.objects.get().game, game)


@override_settings(PRESERVARR_FETCH_COVERS=False)
class DatVerificationScanTests(TestCase):
    def setUp(self):
        import zlib

        from apps.dats.models import DatFile, DatGame

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_dir = Path(self.tmp.name)
        self.platform = Platform.objects.create(
            name="Verification NES", extensions=".nes,.zip,.7z,.chd"
        )
        self.game = Game.objects.create(
            title="Super Mario Bros. (USA)", platform=self.platform
        )
        self.dat = DatFile.objects.create(
            platform=self.platform, name="Nintendo NES"
        )
        self.rom_data = b"verified-rom-content" * 100
        self.expected_crc = f"{zlib.crc32(self.rom_data) & 0xFFFFFFFF:08X}"
        DatGame.objects.create(
            dat=self.dat,
            name=self.game.title,
            rom_name=f"{self.game.title}.nes",
            size=len(self.rom_data),
            crc=self.expected_crc,
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_dir), platform=self.platform
        )

    def scan(self):
        from apps.library.services import scan_root

        return scan_root(self.root)

    def test_plain_file_crc_is_verified_against_the_dat(self):
        (self.root_dir / "Whatever.nes").write_bytes(self.rom_data)

        scan = self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(scan.files_found, 1)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())
        self.assertEqual(game_file.game, self.game)
        self.assertIn("CRC matches", game_file.validation_note)
        self.assertIn("1 valid", scan.message)

    def test_dat_entries_with_different_publishers_are_not_merged(self):
        import zlib

        from apps.dats.models import DatGame

        variant_data = b"tengen-rom-content" * 100
        variant_title = "Super Mario Bros. (USA) (Tengen)"
        DatGame.objects.create(
            dat=self.dat,
            name=variant_title,
            rom_name=f"{variant_title}.nes",
            size=len(variant_data),
            crc=f"{zlib.crc32(variant_data) & 0xFFFFFFFF:08X}",
        )
        (self.root_dir / f"{variant_title}.nes").write_bytes(variant_data)

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertIsNone(game_file.game)
        self.assertFalse(
            self.game.files.filter(pk=game_file.pk).exists()
        )

    def test_region_and_revision_variants_still_match_the_game(self):
        import zlib

        from apps.dats.models import DatGame

        variant_data = b"europe-rev-rom" * 100
        variant_title = "Super Mario Bros. (Europe) (Rev 1)"
        DatGame.objects.create(
            dat=self.dat,
            name=variant_title,
            rom_name=f"{variant_title}.nes",
            size=len(variant_data),
            crc=f"{zlib.crc32(variant_data) & 0xFFFFFFFF:08X}",
        )
        (self.root_dir / f"{variant_title}.nes").write_bytes(variant_data)

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.game, self.game)

    def test_plain_file_with_wrong_crc_is_invalid(self):
        (self.root_dir / "Whatever.nes").write_bytes(b"different-rom" * 100)

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertIn("does not match", game_file.validation_note)

    def test_zip_member_crc_is_verified_instead_of_container_crc(self):
        import zipfile

        archive_path = self.root_dir / "Mystery.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{self.game.title}.nes", self.rom_data)

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())
        self.assertEqual(game_file.archive_member, f"{self.game.title}.nes")
        self.assertEqual(game_file.game, self.game)

    def test_zip_nes_header_is_removed_before_matching_the_dat(self):
        import zipfile

        archive_path = self.root_dir / "Mystery.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                f"{self.game.title}.nes",
                b"\x4e\x45\x53\x1a" + (b"\x00" * 12) + self.rom_data,
            )

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())
        self.assertIn("cartridge header", game_file.validation_note)

    def test_zip_with_wrong_member_crc_is_invalid(self):
        import zipfile

        archive_path = self.root_dir / "Mystery.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{self.game.title}.nes", b"wrong" * 200)

        self.scan()

        self.assertEqual(
            GameFile.objects.get().validation, GameFile.Validation.INVALID
        )

    def test_7z_member_crc_is_verified(self):
        import py7zr

        archive_path = self.root_dir / "Mystery.7z"
        with py7zr.SevenZipFile(archive_path, "w") as archive:
            archive.writestr(self.rom_data, f"{self.game.title}.nes")

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())
        self.assertEqual(game_file.archive_member, f"{self.game.title}.nes")

    def test_chd_is_marked_unsupported_instead_of_comparing_container_crc(self):
        (self.root_dir / "Game.chd").write_bytes(b"chd-container" * 10)

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(
            game_file.validation, GameFile.Validation.UNSUPPORTED
        )
        self.assertEqual(game_file.crc32, "")
        self.assertIn("chdman", game_file.validation_note)

    def test_platform_without_dat_is_unverified_but_still_hashes_the_rom(self):
        from apps.dats.models import DatFile

        DatFile.objects.filter(platform=self.platform).delete()
        (self.root_dir / "Whatever.nes").write_bytes(self.rom_data)

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(
            game_file.validation, GameFile.Validation.UNVERIFIED
        )
        self.assertEqual(game_file.crc32, self.expected_crc.lower())
        self.assertIn("No DAT hashes", game_file.validation_note)

    def test_no_hash_scan_keeps_previous_validation(self):
        (self.root_dir / "Whatever.nes").write_bytes(self.rom_data)
        self.scan()
        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)

        from apps.library.services import scan_root

        scan_root(self.root, compute_hashes=False)

        game_file.refresh_from_db()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)


def _write_cso(path: Path, data: bytes, magic: bytes, block_size: int = 2048):
    """Write a minimal CSO/ZSO image for the streaming reader tests."""
    import struct
    import zlib

    import lz4.block

    blocks = []
    for offset in range(0, len(data), block_size):
        raw = data[offset : offset + block_size]
        if magic == b"ZISO":
            compressed = lz4.block.compress(raw, store_size=False)
        else:
            compressed = zlib.compress(raw)[2:-4]
        if len(compressed) >= len(raw):
            blocks.append((True, raw))
        else:
            blocks.append((False, compressed))

    header_size = 24
    index_size = (len(blocks) + 1) * 4
    position = header_size + index_size
    offsets = [position]
    body = []
    for plain, payload in blocks:
        body.append(payload)
        position += len(payload)
        offsets.append(position)

    header = struct.pack(
        "<4sIQIBB2x", magic, header_size, len(data), block_size, 1, 0
    )
    index = struct.pack(f"<{len(offsets)}I", *offsets)
    path.write_bytes(header + index + b"".join(body))


@override_settings(PRESERVARR_FETCH_COVERS=False)
class DiscImageVerificationScanTests(TestCase):
    def setUp(self):
        import zlib

        from apps.dats.models import DatFile, DatGame

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_dir = Path(self.tmp.name)
        self.platform = Platform.objects.create(
            name="Verification Disc", extensions=".iso,.cso,.zso,.chd"
        )
        self.game = Game.objects.create(
            title="Disc Game", platform=self.platform
        )
        self.dat = DatFile.objects.create(
            platform=self.platform, name="Disc DAT"
        )
        self.payload = (b"disc-payload" * 1024) + b"\x00" * 2048
        self.expected_crc = (
            f"{zlib.crc32(self.payload) & 0xFFFFFFFF:08X}"
        )
        DatGame.objects.create(
            dat=self.dat,
            name=self.game.title,
            rom_name=f"{self.game.title}.iso",
            size=len(self.payload),
            crc=self.expected_crc,
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_dir), platform=self.platform
        )

    def scan(self):
        return scan_root(self.root)

    def test_iso_crc_is_verified(self):
        (self.root_dir / "Disc Game.iso").write_bytes(self.payload)

        scan = self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(scan.files_found, 1)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())

    def test_cso_member_crc_is_verified(self):
        _write_cso(self.root_dir / "Disc Game.cso", self.payload, b"CISO")

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())

    def test_zso_member_crc_is_verified(self):
        _write_cso(self.root_dir / "Disc Game.zso", self.payload, b"ZISO")

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())

    @unittest.skipUnless(shutil.which("chdman"), "chdman is not installed")
    def test_chd_dvd_crc_is_verified(self):
        import subprocess

        source = self.root_dir / "source.iso"
        source.write_bytes(self.payload)
        subprocess.run(
            [
                "chdman",
                "createdvd",
                "-i",
                str(source),
                "-o",
                str(self.root_dir / "Disc Game.chd"),
                "-f",
            ],
            check=True,
            capture_output=True,
        )
        source.unlink()

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.crc32, self.expected_crc.lower())

    @unittest.skipUnless(shutil.which("chdman"), "chdman is not installed")
    def test_chd_cd_track_crc_is_verified(self):
        import subprocess
        import zlib

        from apps.dats.models import DatGame

        frame = 2352
        track1 = bytes([1]) * frame * 10
        pregap = bytes([9]) * frame * 150
        track2 = bytes([2]) * frame * 5
        image = track1 + pregap + track2
        source_bin = self.root_dir / "source.bin"
        source_bin.write_bytes(image)
        (self.root_dir / "source.cue").write_text(
            'FILE "source.bin" BINARY\n'
            "  TRACK 01 MODE2/2352\n"
            "    INDEX 01 00:00:00\n"
            "  TRACK 02 MODE2/2352\n"
            "    INDEX 00 00:00:10\n"
            "    INDEX 01 00:02:10\n"
        )
        subprocess.run(
            [
                "chdman",
                "createcd",
                "-i",
                str(self.root_dir / "source.cue"),
                "-o",
                str(self.root_dir / "Disc Game.chd"),
                "-f",
            ],
            check=True,
            capture_output=True,
        )
        source_bin.unlink()
        (self.root_dir / "source.cue").unlink()

        DatGame.objects.filter(dat=self.dat).delete()
        DatGame.objects.create(
            dat=self.dat,
            name=self.game.title,
            rom_name="Disc Game (Track 1).bin",
            size=len(track1),
            crc=f"{zlib.crc32(track1) & 0xFFFFFFFF:08X}",
        )
        DatGame.objects.create(
            dat=self.dat,
            name=self.game.title,
            rom_name="Disc Game (Track 2).bin",
            size=len(pregap + track2),
            crc=f"{zlib.crc32(pregap + track2) & 0xFFFFFFFF:08X}",
        )

        self.scan()

        game_file = GameFile.objects.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertIn("Track", game_file.validation_note)
        self.assertEqual(game_file.game, self.game)


class ImportFormatTests(TestCase):
    def setUp(self):
        import tempfile as _tempfile

        self.tmp = _tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.library = self.base / "library"
        self.override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.library),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        from apps.dats.models import DatFile, DatGame

        self.platform = Platform.objects.create(
            name="Import SNES",
            extensions=".sfc",
            folder_name="snes",
            import_format="zip",
            compression_level=1,
        )
        self.dat = DatFile.objects.create(
            platform=self.platform,
            name="Nintendo - Super Nintendo Entertainment System",
        )
        DatGame.objects.create(
            dat=self.dat,
            name="Super Mario World (USA)",
            rom_name="Super Mario World (USA).sfc",
            crc="F725AEC6",
        )
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )

    def _import(self, source: Path, **kwargs):
        from types import SimpleNamespace

        from apps.library.importing import import_source

        fake_verifier = SimpleNamespace(
            verify=lambda *args: SimpleNamespace(
                validation=GameFile.Validation.UNVERIFIED,
                note="",
                crc32="",
                dat_entry_name="",
            )
        )
        with patch(
            "apps.library.importing.ensure_platform_root"
        ), patch("apps.library.importing.index_library_files"), patch(
            "apps.library.importing.DatVerifier",
            return_value=fake_verifier,
        ):
            return import_source(source, self.game, **kwargs)

    def test_invalid_crc_payload_is_not_written(self):
        import zipfile

        from apps.library.importing import import_source

        source = self.base / "download.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("Super Mario World (USA).sfc", b"bad-rom")

        with patch(
            "apps.library.importing.ensure_platform_root"
        ), patch("apps.library.importing.index_library_files"):
            result = import_source(source, self.game)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [])
        self.assertTrue(result.errors)
        self.assertFalse(result.retryable)
        self.assertFalse(target.exists())

    def test_damaged_archive_error_is_retryable(self):
        from apps.library.importing import import_source

        source = self.base / "damaged.zip"
        source.write_bytes(b"not a zip")

        with patch(
            "apps.library.importing.ensure_platform_root"
        ), patch("apps.library.importing.index_library_files"):
            result = import_source(source, self.game)

        self.assertEqual(result.written, [])
        self.assertTrue(result.errors)
        self.assertTrue(result.retryable)

    def test_zip_import_uses_dat_name_and_platform_folder(self):
        import zipfile

        source = self.base / "download.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("nested/random-name.sfc", b"rom-data")

        result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [target])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.namelist(), ["Super Mario World (USA).sfc"]
            )
            self.assertEqual(
                archive.read("Super Mario World (USA).sfc"), b"rom-data"
            )

    def test_import_indexes_only_written_files_without_full_platform_scan(self):
        import zipfile
        from types import SimpleNamespace

        from apps.core.models import SearchDocument
        from apps.library.importing import import_source
        from apps.library.services import ensure_platform_root

        root = ensure_platform_root(self.platform)
        existing_path = Path(root.path) / "Existing (USA).sfc"
        existing_path.write_bytes(b"old")
        existing_file = GameFile.objects.create(
            root=root,
            game=self.game,
            relative_path=existing_path.name,
            file_name=existing_path.name,
            extension=".sfc",
            size_bytes=3,
            crc32="deadbeef",
            validation=GameFile.Validation.VALID,
            validated_at=timezone.now(),
        )
        unrelated_path = Path(root.path) / "Unrelated (USA).sfc"
        unrelated_path.write_bytes(b"new")

        source = self.base / "download.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("whatever.sfc", b"rom-data")
        verifier = SimpleNamespace(
            verify=lambda *args: SimpleNamespace(
                validation=GameFile.Validation.UNVERIFIED,
                note="",
                crc32="",
                dat_entry_name="",
                dat_variant_group="",
                archive_member="",
            )
        )

        with patch(
            "apps.library.importing.DatVerifier", return_value=verifier
        ), patch("apps.library.services.scan_root") as full_scan:
            result = import_source(source, self.game)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [target])
        full_scan.assert_not_called()
        self.assertTrue(GameFile.objects.filter(pk=existing_file.pk).exists())
        imported_file = GameFile.objects.get(
            root=root, relative_path=target.name
        )
        self.assertEqual(imported_file.game_id, self.game.pk)
        self.assertTrue(
            SearchDocument.objects.filter(
                kind=SearchDocument.KIND_FILE,
                object_id=imported_file.pk,
            ).exists()
        )
        self.assertFalse(
            GameFile.objects.filter(
                root=root, relative_path=unrelated_path.name
            ).exists()
        )
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.OWNED)

    def test_raw_import_does_not_create_a_temporary_workspace(self):
        source = self.base / "whatever.sfc"
        source.write_bytes(b"rom-data")

        with patch(
            "apps.library.importing.tempfile.mkdtemp"
        ) as make_temp:
            result = self._import(source)

        self.assertEqual(result.written, [self.library / "snes" / "Super Mario World (USA).zip"])
        make_temp.assert_not_called()

    def test_targeted_zip_payload_streams_only_the_requested_member(self):
        import zipfile

        from apps.library.importing import _iter_zip_payloads

        source = self.base / "multi.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("nested/first.sfc", b"first")
            archive.writestr("nested/second.sfc", b"second")

        with patch(
            "apps.library.importing.tempfile.mkdtemp"
        ) as make_temp:
            payloads = list(
                _iter_zip_payloads(
                    source,
                    self.platform,
                    target="nested/second.sfc",
                )
            )

        self.assertEqual([item.name for item in payloads], ["second.sfc"])
        self.assertEqual(payloads[0].size, len(b"second"))
        with payloads[0].open() as reader:
            self.assertEqual(reader.read(), b"second")
        make_temp.assert_not_called()

    def test_targeted_7z_payload_streams_only_the_requested_member(self):
        import py7zr

        from apps.library.importing import _iter_7z_payloads

        first = self.base / "first.sfc"
        first.write_bytes(b"first")
        second = self.base / "second.sfc"
        second.write_bytes(b"second")
        archive_path = self.base / "multi.7z"
        with py7zr.SevenZipFile(archive_path, "w") as archive:
            archive.write(first, arcname="first.sfc")
            archive.write(second, arcname="second.sfc")

        with patch(
            "apps.library.importing.tempfile.mkdtemp"
        ) as make_temp:
            payloads = list(
                _iter_7z_payloads(
                    archive_path,
                    self.platform,
                    target="second.sfc",
                )
            )

        self.assertEqual([item.name for item in payloads], ["second.sfc"])
        self.assertEqual(payloads[0].size, len(b"second"))
        with payloads[0].open() as reader:
            self.assertEqual(reader.read(), b"second")
        make_temp.assert_not_called()

    def test_archive_member_crc_failure_leaves_no_partial_file(self):
        import zipfile

        source = self.base / "corrupt.zip"
        with zipfile.ZipFile(
            source, "w", compression=zipfile.ZIP_STORED
        ) as archive:
            archive.writestr("Super Mario World (USA).sfc", b"rom-data")
        damaged = source.read_bytes().replace(b"rom-data", b"rom-datX")
        source.write_bytes(damaged)

        result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [])
        self.assertTrue(result.errors)
        self.assertFalse(target.exists())
        self.assertFalse(
            target.with_name(f"{target.name}.part").exists()
        )
        self.assertFalse(list(self.base.glob("preservarr-import-*")))

    def test_stream_packing_reads_payloads_in_bounded_chunks(self):
        import zipfile
        import zlib
        from contextlib import contextmanager

        import py7zr

        from apps.library.packing import pack_7z, pack_zip
        from apps.library.streaming import CHUNK_SIZE, StreamPayload

        data = bytes(range(256)) * (9 * 4096)

        class ChunkedPayload(StreamPayload):
            def __init__(self):
                super().__init__(
                    "game.bin",
                    len(data),
                    crc32=f"{zlib.crc32(data) & 0xFFFFFFFF:08X}",
                )
                self.read_sizes = []

            @contextmanager
            def open(self):
                state = {"pos": 0}

                class Reader:
                    def read(self, size=-1):
                        if size is None or size < 0 or size > CHUNK_SIZE:
                            raise AssertionError(
                                f"Unbounded read request: {size}"
                            )
                        self.read_sizes.append(size)
                        chunk = data[state["pos"] : state["pos"] + size]
                        state["pos"] += len(chunk)
                        return chunk

                reader = Reader()
                reader.read_sizes = self.read_sizes
                yield reader

        payload = ChunkedPayload()
        zip_target = self.base / "chunked.zip"
        pack_zip(payload, zip_target, "game.bin", 1)
        with zipfile.ZipFile(zip_target) as archive:
            self.assertEqual(archive.read("game.bin"), data)
        self.assertGreater(len(payload.read_sizes), 1)

        payload = ChunkedPayload()
        seven_target = self.base / "chunked.7z"
        pack_7z(payload, seven_target, "game.bin", 1)
        extracted = self.base / "chunked-7z"
        with py7zr.SevenZipFile(seven_target) as archive:
            archive.extract(path=extracted)
        self.assertEqual((extracted / "game.bin").read_bytes(), data)
        self.assertGreater(len(payload.read_sizes), 1)

    def test_cso_payload_streams_in_blocks_without_temp_workspace(self):
        from apps.library.packing import pack_cso
        from apps.library.streaming import StreamPayload

        data = b"compressible-iso-data" * 4096

        class BlockPayload(StreamPayload):
            def __init__(self):
                super().__init__("game.iso", len(data))

            def open(self):
                from contextlib import contextmanager

                @contextmanager
                def opener():
                    from apps.library.streaming import IteratorReader

                    yield IteratorReader(
                        data[index : index + 2048]
                        for index in range(0, len(data), 2048)
                    )

                return opener()

        target = self.base / "streamed.cso"
        pack_cso(BlockPayload(), target, 1)
        from apps.library.discimages import CsoReader

        with CsoReader(target) as reader:
            self.assertEqual(b"".join(reader.chunks()), data)

    def test_hardlink_mode_links_the_original_payload(self):
        source = self.base / "whatever.sfc"
        source.write_bytes(b"rom-data")

        result = self._import(source, mode="hardlink")

        target = self.library / "snes" / "Super Mario World (USA).sfc"
        self.assertEqual(result.written, [target])
        self.assertTrue(source.exists())
        self.assertTrue(target.exists())
        self.assertEqual(
            source.stat().st_ino, target.stat().st_ino
        )

    def test_move_mode_moves_the_original_payload(self):
        source = self.base / "whatever.sfc"
        source.write_bytes(b"rom-data")

        result = self._import(source, mode="move")

        target = self.library / "snes" / "Super Mario World (USA).sfc"
        self.assertEqual(result.written, [target])
        self.assertFalse(source.exists())
        self.assertTrue(target.exists())

    def test_hardlink_falls_back_to_copy_across_filesystems(self):
        source = self.base / "whatever.sfc"
        source.write_bytes(b"rom-data")

        with patch(
            "apps.library.importing.os.link",
            side_effect=OSError(errno.EXDEV, "cross-device link"),
        ):
            result = self._import(source, mode="hardlink")

        target = self.library / "snes" / "Super Mario World (USA).sfc"
        self.assertEqual(result.written, [target])
        self.assertTrue(source.exists())
        self.assertTrue(target.exists())
        self.assertTrue(result.warnings)
        self.assertIn("hardlink not possible", result.warnings[0])

    def test_zip_member_name_matches_game_without_a_dat_crc(self):
        import zipfile

        source = self.base / "download.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr(
                "nested/Super Mario World (USA).sfc", b"not-in-the-dat"
            )

        result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [target])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.namelist(), ["Super Mario World (USA).sfc"]
            )

    def test_headerless_nes_payload_is_ignored(self):
        import zipfile

        nes = Platform.objects.create(
            name="Import NES",
            extensions=".nes",
            folder_name="nes",
            import_format="zip",
            compression_level=1,
        )
        game = Game.objects.create(
            title="Adventures of Lex and Grim, The (World)", platform=nes
        )
        source = self.base / "headerless.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr(
                "Adventures of Lex and Grim, The (World).unh", b"rom-data"
            )

        from apps.library.importing import import_source

        with patch(
            "apps.library.importing.ensure_platform_root"
        ), patch("apps.library.importing.index_library_files"):
            result = import_source(source, game)

        self.assertEqual(result.written, [])
        self.assertEqual(result.skipped, [])

    def test_7z_import_uses_the_configured_format(self):
        import py7zr

        self.platform.import_format = "7z"
        self.platform.save(update_fields=["import_format"])
        source = self.base / "download.zip"
        import zipfile

        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("whatever.sfc", b"rom-data")

        result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).7z"
        self.assertEqual(result.written, [target])
        with py7zr.SevenZipFile(target) as archive:
            self.assertEqual(
                archive.getnames(), ["Super Mario World (USA).sfc"]
            )

    def test_archive_expansion_size_limit_is_enforced(self):
        import zipfile

        source = self.base / "oversized.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("whatever.sfc", b"x" * 100)

        with override_settings(PRESERVARR_MAX_IMPORT_BYTES=10):
            result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [])
        self.assertTrue(result.errors)
        self.assertFalse(target.exists())

    def test_archive_already_in_destination_format_is_copied_as_is(self):
        import zipfile

        source = self.base / "Super Mario World (USA).zip"
        with zipfile.ZipFile(
            source, "w", compression=zipfile.ZIP_STORED
        ) as archive:
            archive.writestr(
                "Super Mario World (USA).sfc", b"rom-data"
            )

        with patch("apps.library.importing.pack_zip") as pack:
            result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        pack.assert_not_called()
        self.assertEqual(result.written, [target])
        self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_cso_already_in_destination_format_is_copied_without_repacking(self):
        self.platform.extensions = ".iso"
        self.platform.import_format = "cso"
        self.platform.save(
            update_fields=["extensions", "import_format"]
        )
        source = self.base / "Super Mario World (USA).cso"
        _write_cso(source, b"rom-data", b"CISO")

        with patch("apps.library.importing.pack_cso") as pack:
            result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).cso"
        pack.assert_not_called()
        self.assertEqual(result.written, [target])
        self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_cso_to_zip_streams_iso_without_temp_workspace(self):
        import zipfile

        self.platform.extensions = ".iso"
        self.platform.import_format = "zip"
        self.platform.save(
            update_fields=["extensions", "import_format"]
        )
        source = self.base / "Super Mario World (USA).cso"
        payload = b"compressible-iso-data" * 128
        _write_cso(source, payload, b"CISO")

        with patch(
            "apps.library.importing.tempfile.mkdtemp"
        ) as make_temp:
            result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        make_temp.assert_not_called()
        self.assertEqual(result.written, [target])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.read("Super Mario World (USA).sfc"), payload
            )

    def test_unsupported_7z_method_reports_manual_extraction_hint(self):
        import subprocess

        from apps.library.importing import _iter_7z_payloads
        from apps.library.streaming import StreamingError

        executable = None
        for name in ("7zz", "7z", "7za"):
            executable = shutil.which(name)
            if executable:
                break
        if not executable:
            self.skipTest("7z CLI is not installed to create the fixture.")
        payload = self.base / "bcj2.sfc"
        payload.write_bytes(b"bcj2-rom-data" * 100)
        archive_path = self.base / "bcj2.7z"
        command = [
            executable,
            "a",
            "-t7z",
            "-m0=BCJ2",
            "-m1=LZMA2",
            "-m2=LZMA2",
            "-m3=LZMA2",
            "-mb0:1",
            "-mb0s1:2",
            "-mb0s2:3",
            str(archive_path),
            str(payload),
        ]
        created = subprocess.run(
            command, capture_output=True, text=True, check=False
        )
        if created.returncode != 0:
            self.skipTest(f"Could not create BCJ2 fixture: {created.stderr}")

        members = list(_iter_7z_payloads(archive_path, self.platform))
        self.assertEqual([member.name for member in members], ["bcj2.sfc"])
        with self.assertRaises(StreamingError) as raised:
            with members[0].open() as reader:
                while reader.read(1024 * 1024):
                    pass
        self.assertIn("manually", str(raised.exception))

    def test_unsafe_7z_member_path_is_rejected(self):
        import py7zr

        from apps.library.importing import _iter_7z_payloads
        from apps.library.packing import PackingError

        payload = self.base / "payload.sfc"
        payload.write_bytes(b"rom-data")
        archive_path = self.base / "unsafe.7z"
        with py7zr.SevenZipFile(archive_path, "w") as archive:
            archive.write(payload, arcname="../escaped.sfc")
        workspace = self.base / "workspace"
        workspace.mkdir()

        with self.assertRaises(PackingError):
            list(_iter_7z_payloads(archive_path, self.platform))
        self.assertFalse((workspace / "escaped.sfc").exists())

    def test_nested_archive_is_extracted_before_packing(self):
        import io
        import zipfile

        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as archive:
            archive.writestr("rom.sfc", b"rom-data")
        source = self.base / "download.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("inner.zip", inner.getvalue())

        result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).zip"
        self.assertEqual(result.written, [target])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.read("Super Mario World (USA).sfc"), b"rom-data"
            )

    def test_nested_torrent_directory_is_flattened(self):
        source = self.base / "torrent" / "some" / "deep" / "folder"
        source.mkdir(parents=True)
        (source / "random.sfc").write_bytes(b"rom-data")

        result = self._import(self.base / "torrent")

        self.assertEqual(
            result.written,
            [self.library / "snes" / "Super Mario World (USA).zip"],
        )
        self.assertFalse(
            (self.library / "snes" / "torrent").exists()
        )

    def test_rom_and_disc_payloads_use_their_own_formats(self):
        self.platform.extensions = ".sfc,.iso"
        self.platform.import_format = "7z"
        self.platform.disc_import_format = "cso"
        self.platform.save(
            update_fields=["extensions", "import_format", "disc_import_format"]
        )

        rom_source = self.base / "download-rom.zip"
        import zipfile

        with zipfile.ZipFile(rom_source, "w") as archive:
            archive.writestr("Super Mario World (USA).sfc", b"rom-data")
        rom_result = self._import(rom_source)

        iso_source = self.base / "Super Mario World (USA).iso"
        iso_source.write_bytes(b"\x00" * 4096)
        iso_result = self._import(iso_source)

        self.assertEqual(
            rom_result.written,
            [self.library / "snes" / "Super Mario World (USA).7z"],
        )
        self.assertEqual(
            iso_result.written,
            [self.library / "snes" / "Super Mario World (USA).cso"],
        )

    def test_chd_conversion_reports_activity_and_uses_configured_timeout(
        self,
    ):
        import time

        self.platform.extensions = ".iso"
        self.platform.disc_import_format = "chd"
        self.platform.save(
            update_fields=["extensions", "disc_import_format"]
        )
        source = self.base / "Super Mario World (USA).iso"
        source.write_bytes(b"\x00" * 4096)
        captured_timeout = []

        def slow_pack_chd(
            source_path, destination, codecs=None, *, timeout=None
        ):
            captured_timeout.append(timeout)
            time.sleep(0.25)
            destination.write_bytes(b"chd")
            return destination

        activity_calls = []
        with override_settings(
            PRESERVARR_CHD_TIMEOUT=12345
        ), patch(
            "apps.library.importing.ACTIVITY_HEARTBEAT_SECONDS", 0.05
        ), patch(
            "apps.library.importing.pack_chd", side_effect=slow_pack_chd
        ):
            result = self._import(
                source,
                activity=lambda: activity_calls.append(True),
            )

        self.assertEqual(
            result.written,
            [self.library / "snes" / "Super Mario World (USA).chd"],
        )
        self.assertEqual(captured_timeout, [12345])
        self.assertTrue(activity_calls)

    def test_chd_import_passes_the_compression_codec(self):
        from types import SimpleNamespace

        from apps.library.packing import pack_chd

        source = self.base / "game.iso"
        source.write_bytes(b"\x00" * 4096)
        destination = self.base / "game.chd"
        captured = {}

        def fake_run(arguments, **kwargs):
            captured["arguments"] = arguments
            output = Path(arguments[arguments.index("-o") + 1])
            output.write_bytes(b"chd")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch(
            "apps.library.packing.shutil.which",
            return_value="/usr/bin/chdman",
        ), patch(
            "apps.library.packing.subprocess.run", side_effect=fake_run
        ):
            pack_chd(source, destination, ["lzma", "zlib"])

        self.assertIn("-c", captured["arguments"])
        self.assertIn(
            "lzma,zlib",
            captured["arguments"],
        )

    def test_chd_cd_codecs_are_rejected_for_iso_sources(self):
        from apps.library.packing import PackingError, pack_chd

        source = self.base / "game.iso"
        source.write_bytes(b"\x00" * 4096)

        with patch(
            "apps.library.packing.shutil.which",
            return_value="/usr/bin/chdman",
        ):
            with self.assertRaises(PackingError):
                pack_chd(source, self.base / "game.chd", ["cdlz"])

    def test_iso_can_be_packed_as_cso(self):
        from apps.library.discimages import CsoReader

        self.platform.extensions = ".iso"
        self.platform.import_format = "cso"
        self.platform.save(update_fields=["extensions", "import_format"])
        source = self.base / "Super Mario World (USA).iso"
        payload = b"\x00" * 4096
        source.write_bytes(payload)

        result = self._import(source)

        target = self.library / "snes" / "Super Mario World (USA).cso"
        self.assertEqual(result.written, [target])
        with CsoReader(target) as reader:
            self.assertEqual(b"".join(reader.chunks()), payload)

    def test_cso_roundtrip_keeps_uncompressed_blocks(self):
        import os as _os

        from apps.library.discimages import CsoReader
        from apps.library.packing import pack_cso

        source = self.base / "random.iso"
        payload = _os.urandom(4096)
        source.write_bytes(payload)
        target = self.base / "random.cso"

        pack_cso(source, target, 1)

        with CsoReader(target) as reader:
            self.assertEqual(b"".join(reader.chunks()), payload)

    def test_zso_roundtrip_keeps_uncompressed_blocks(self):
        import os as _os

        from apps.library.discimages import CsoReader
        from apps.library.packing import pack_zso

        source = self.base / "random.iso"
        payload = _os.urandom(4096)
        source.write_bytes(payload)
        target = self.base / "random.zso"

        pack_zso(source, target, 1)

        with CsoReader(target) as reader:
            self.assertEqual(b"".join(reader.chunks()), payload)

    def test_cso_roundtrip_with_index_shift(self):
        from apps.library.discimages import CsoReader
        from apps.library.packing import pack_cso

        source = self.base / "shifted.iso"
        payload = b"abc" * 4096
        source.write_bytes(payload)
        target = self.base / "shifted.cso"

        with patch(
            "apps.library.packing._cso_index_shift", return_value=1
        ):
            pack_cso(source, target, 1)

        with CsoReader(target) as reader:
            self.assertEqual(reader.index_shift, 1)
            self.assertEqual(b"".join(reader.chunks()), payload)

    def test_zso_roundtrip_with_index_shift(self):
        from apps.library.discimages import CsoReader
        from apps.library.packing import pack_zso

        source = self.base / "shifted.iso"
        payload = (b"some compressible data " * 200 + bytes(range(256))) * 8
        source.write_bytes(payload)
        target = self.base / "shifted.zso"

        with patch(
            "apps.library.packing._cso_index_shift", return_value=1
        ):
            pack_zso(source, target, 1)

        with CsoReader(target) as reader:
            self.assertEqual(reader.index_shift, 1)
            self.assertEqual(b"".join(reader.chunks()), payload)

    def test_cso_index_shift_grows_for_large_images(self):
        from apps.library.packing import _cso_index_shift

        self.assertEqual(_cso_index_shift(1 << 30, 512 * 1024), 0)
        self.assertEqual(_cso_index_shift((1 << 31) - 1, 1024 * 1024), 1)
        self.assertEqual(_cso_index_shift(1 << 32, 2 * 1024 * 1024), 2)
        self.assertEqual(_cso_index_shift(1 << 40, 512 * 1024 * 1024), 10)


class ScanHistoryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="scans-user", password="secret"
        )
        self.client.force_login(self.user)
        self.platform = Platform.objects.create(name="Scans SNES")
        self.root = RootFolder.objects.create(
            path="/tmp/scans-history-tests", platform=self.platform
        )

    def _scan(self, message, days_ago):
        from datetime import timedelta

        scan = LibraryScan.objects.create(
            root=self.root,
            status=LibraryScan.Status.COMPLETED,
            message=message,
        )
        LibraryScan.objects.filter(pk=scan.pk).update(
            started_at=timezone.now() - timedelta(days=days_ago)
        )
        return scan

    @override_settings(PRESERVARR_SCAN_HISTORY_DAYS=30)
    def test_scan_list_only_shows_recent_history(self):
        self._scan("Recent scan", 5)
        self._scan("Old scan", 60)

        response = self.client.get(reverse("library:scans"))

        self.assertContains(response, "Recent scan")
        self.assertNotContains(response, "Old scan")


class MultiDiscSetTests(TestCase):
    def setUp(self):
        from apps.dats.models import DatFile, DatGame

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.platform = Platform.objects.create(
            name="Multi Disc Test",
            extensions=".chd,.cue,.bin",
            folder_name="multi-disc",
            import_format="chd",
        )
        self.dat = DatFile.objects.create(
            platform=self.platform, name="Multi Disc DAT"
        )
        for disc, suffix in (
            ("Disc 1", ".chd"),
            ("Disc 2", ".chd"),
        ):
            DatGame.objects.create(
                dat=self.dat,
                name=f"Great Game (USA) ({disc})",
                rom_name=f"Great Game (USA) ({disc}){suffix}",
            )
        self.game = Game.objects.create(
            title="Great Game", platform=self.platform
        )
        self.library = self.base / "library" / "multi-disc"
        self.library.mkdir(parents=True)
        self.root, _ = RootFolder.objects.get_or_create(
            path=str(self.library), defaults={"platform": self.platform}
        )

    def _register(self, *paths):
        for path in paths:
            GameFile.objects.create(
                root=self.root,
                game=self.game,
                relative_path=path.name,
                file_name=path.name,
                extension=path.suffix.lower(),
                size_bytes=path.stat().st_size,
            )

    def test_playlist_is_created_when_all_discs_are_present(self):
        from apps.library.sets import ensure_playlist

        first = self.library / "Great Game (USA) (Disc 1).chd"
        second = self.library / "Great Game (USA) (Disc 2).chd"
        first.write_bytes(b"disc1")
        second.write_bytes(b"disc2")
        self._register(first, second)

        playlist, warning = ensure_playlist(self.game)

        self.assertIsNotNone(playlist)
        self.assertEqual(warning, "")
        self.assertEqual(
            playlist.read_text(encoding="utf-8"),
            "Great Game (USA) (Disc 1).chd\n"
            "Great Game (USA) (Disc 2).chd\n",
        )

    def test_non_disc_import_does_not_scan_sibling_files(self):
        from apps.library.sets import ensure_playlist

        archive = self.library / "Great Game (USA).zip"
        archive.write_bytes(b"zip")
        self._register(archive)

        with patch.object(
            Path,
            "iterdir",
            side_effect=AssertionError("scanned the platform directory"),
        ):
            playlist, warning = ensure_playlist(self.game)

        self.assertIsNone(playlist)
        self.assertEqual(warning, "")

    def test_incomplete_set_returns_a_warning(self):
        from apps.library.sets import ensure_playlist

        first = self.library / "Great Game (USA) (Disc 1).chd"
        first.write_bytes(b"disc1")
        self._register(first)

        playlist, warning = ensure_playlist(self.game)

        self.assertIsNone(playlist)
        self.assertIn("only 1 of 2 discs", warning)

    def test_cue_descriptors_are_listed_instead_of_bin_tracks(self):
        from apps.library.sets import ensure_playlist

        paths = []
        for disc in ("Disc 1", "Disc 2"):
            for suffix in (".cue", ".bin"):
                path = self.library / f"Great Game (USA) ({disc}){suffix}"
                path.write_bytes(b"data")
                paths.append(path)

        self._register(*paths)
        playlist, _warning = ensure_playlist(self.game)

        self.assertIsNotNone(playlist)
        self.assertEqual(
            playlist.read_text(encoding="utf-8"),
            "Great Game (USA) (Disc 1).cue\n"
            "Great Game (USA) (Disc 2).cue\n",
        )

    def test_importing_two_discs_does_not_skip_the_second_game_file(self):
        from types import SimpleNamespace

        from apps.library.importing import import_source

        sources = []
        for disc in ("Disc 1", "Disc 2"):
            source = self.base / f"Great Game (USA) ({disc}).chd"
            source.write_bytes(b"data")
            sources.append(source)
        verifier = SimpleNamespace(
            verify=lambda *args: SimpleNamespace(
                validation=GameFile.Validation.UNVERIFIED,
                note="",
                crc32="",
                archive_member="",
                dat_entry_name="",
                dat_variant_group="",
            )
        )
        with patch.object(
            Path,
            "iterdir",
            side_effect=AssertionError("scanned the platform directory"),
        ), patch(
            "apps.library.importing.DatVerifier", return_value=verifier
        ):
            first = import_source(sources[0], self.game)
            second = import_source(sources[1], self.game)

        self.assertEqual(len(first.written), 1)
        self.assertEqual(len(second.written), 1)
        self.assertTrue((self.library / "Great Game (USA) (Disc 1).chd").exists())
        self.assertTrue((self.library / "Great Game (USA) (Disc 2).chd").exists())
        self.assertTrue((self.library / "Great Game.m3u").exists())

    def test_missing_part_markers_detect_unowned_discs(self):
        from apps.library.parts import missing_part_markers

        self.assertEqual(
            missing_part_markers(self.game), {"disc1", "disc2"}
        )
        disc_one = self.library / "Great Game (USA) (Disc 1).chd"
        disc_one.write_bytes(b"disc-one")
        GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path=disc_one.name,
            file_name=disc_one.name,
            extension=".chd",
            archive_member="Track 1",
        )
        self.assertEqual(missing_part_markers(self.game), {"disc2"})

    def test_expected_discs_counts_unique_part_markers(self):
        from apps.dats.models import DatGame
        from apps.library.sets import _expected_discs

        DatGame.objects.create(
            dat=self.dat,
            name="Great Game (Europe) (Disc 1)",
            rom_name="Great Game (Europe) (Disc 1).chd",
        )

        self.assertEqual(_expected_discs(self.game), 2)

    def test_disk_and_disc_spelling_share_every_marker(self):
        from apps.games.titles import (
            normalize_clone_title,
            normalize_release_title,
            release_part_marker,
        )

        self.assertEqual(
            release_part_marker("Game (Disk 2)"),
            release_part_marker("Game (Disc 2)"),
        )
        self.assertEqual(release_part_marker("Game (Disk 2)"), "disc2")
        self.assertEqual(
            release_part_marker("Game (Disk 1)[Disk 0]"),
            release_part_marker("Game (Disc 1) (Disc 0)"),
        )
        self.assertEqual(
            release_part_marker("Game (Disk 1 of 2 Side A)"),
            "disc1of2sidea",
        )
        self.assertEqual(
            release_part_marker("Game (Tape 1 of 2)"), "tape1of2"
        )
        self.assertEqual(
            release_part_marker("Game (Part I)"), "parti"
        )
        self.assertNotEqual(
            release_part_marker("Game (Bonus Disc Part 1/2)"),
            release_part_marker("Game (Bonus Disc Part 2/2)"),
        )
        self.assertEqual(
            release_part_marker("Game (Evolution Disc)"), ""
        )
        self.assertEqual(
            normalize_release_title(
                "Rival Schools (Disc 2) (Evolution Disc)"
            ),
            normalize_release_title(
                "Rival Schools (Disc 1) (Arcade Disc)"
            ),
        )
        self.assertEqual(
            normalize_clone_title("Game (USA) (Disk 1)"),
            normalize_clone_title("Game (Europe) (Disc 1)"),
        )

    def test_folder_import_accepts_disk_spelling_but_not_other_revision(self):
        from types import SimpleNamespace

        from apps.library.folder_import import _is_additional_disc

        disc_two = SimpleNamespace(
            name="Great Game (USA) (Disk 2)", region="USA"
        )
        self.assertTrue(
            _is_additional_disc(
                disc_two, ["Great Game (USA) (Disc 1).chd"]
            )
        )
        proto = SimpleNamespace(
            name="Great Game (USA) (Proto 1) (Disc 2)", region="USA"
        )
        self.assertFalse(
            _is_additional_disc(
                proto, ["Great Game (USA) (Disc 1).chd"]
            )
        )

    def test_disc_marker_recognizes_compound_and_side_tags(self):
        from apps.games.titles import release_part_marker

        self.assertEqual(release_part_marker("Game (Side A)"), "sidea")
        self.assertEqual(release_part_marker("Game - Side A"), "sidea")
        self.assertEqual(
            release_part_marker("Game (Tape 1 of 2 Side A)"), "tape1of2sidea"
        )
        self.assertNotEqual(
            release_part_marker("Game (Tape 1 of 2 Side A)"),
            release_part_marker("Game (Tape 2 of 2 Side B)"),
        )
        self.assertEqual(release_part_marker("Side Arms"), "")


class DosPackageImportTests(TestCase):
    def setUp(self):
        import tempfile as _tempfile
        import zlib

        from apps.dats.models import DatFile, DatGame

        self.tmp = _tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.incoming = self.base / "incoming"
        self.incoming.mkdir()
        self.override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.platform = Platform.objects.create(
            name="DOS Batch",
            slug="dos-batch",
            extensions=".zip,.exe,.dat,.bin",
            folder_name="dos-batch",
            import_format="zip",
            compression_level=1,
        )
        self.dat = DatFile.objects.create(
            platform=self.platform, name="DOS Batch DAT"
        )
        self.package_name = "DOS Package.zip"
        self.files = {
            "GAME.EXE": b"game exe data",
            "DATA.DAT": b"data dat",
            "SUB\\FILE.BIN": b"nested data",
        }
        self.game = Game.objects.create(
            title=self.package_name, platform=self.platform
        )
        for rom_name, payload in self.files.items():
            DatGame.objects.create(
                dat=self.dat,
                name=self.package_name,
                rom_name=rom_name,
                size=len(payload),
                crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
            )

    def _source_zip(self, extra=None):
        import zipfile

        source = self.incoming / self.package_name
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
            for rom_name, payload in self.files.items():
                archive.writestr(rom_name.replace("\\", "/"), payload)
            for name, payload in (extra or {}).items():
                archive.writestr(name, payload)
        return source

    def _target(self):
        return (
            self.base
            / "library"
            / "dos-batch"
            / self.package_name
        )

    def test_dos_package_zip_imports_all_members_in_one_batch(self):
        import zipfile
        from unittest.mock import patch

        from apps.library.folder_import import import_folder

        source = self._source_zip()
        with patch(
            "apps.library.importing.shutil.copy2", wraps=shutil.copy2
        ) as copy:
            result = import_folder(self.incoming)

        target = self._target()
        self.assertEqual(result["imported"], 1)
        self.assertFalse(result["errors"])
        self.assertEqual(copy.call_count, 1)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {"GAME.EXE", "DATA.DAT", "SUB/FILE.BIN"},
            )

    def test_dos_package_ignores_extra_files_with_warning(self):
        import zipfile

        from apps.library.folder_import import import_folder

        self._source_zip(extra={"EXTRA.TXT": b"not in DAT"})

        result = import_folder(self.incoming)

        target = self._target()
        self.assertEqual(result["imported"], 1)
        self.assertTrue(
            any("unexpected file" in item for item in result["warnings"])
        )
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {"GAME.EXE", "DATA.DAT", "SUB/FILE.BIN"},
            )
            self.assertNotIn("EXTRA.TXT", archive.namelist())

    def test_dos_package_rejects_member_with_wrong_crc(self):
        import zipfile
        import zlib

        from apps.library.folder_import import import_folder

        self.files["GAME.EXE"] = b"wrong game exe data"
        source = self._source_zip()
        # Restore the DAT expectation for GAME.EXE.
        from apps.dats.models import DatGame

        DatGame.objects.filter(
            dat=self.dat, rom_name="GAME.EXE"
        ).update(
            size=len(b"game exe data"),
            crc=f"{zlib.crc32(b'game exe data') & 0xFFFFFFFF:08X}",
        )

        result = import_folder(self.incoming)

        target = self._target()
        self.assertEqual(result["imported"], 1)
        with zipfile.ZipFile(target) as archive:
            self.assertNotIn("GAME.EXE", archive.namelist())
            self.assertIn("DATA.DAT", archive.namelist())
        self.assertTrue(source.exists())

    def test_download_import_uses_dos_package_batch(self):
        import zipfile

        from apps.library.importing import import_source

        source = self._source_zip()

        result = import_source(
            source,
            self.game,
            platform=self.platform,
            scan=False,
        )

        target = self._target()
        self.assertEqual(result.written, [target])
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {"GAME.EXE", "DATA.DAT", "SUB/FILE.BIN"},
            )

    def test_dos_package_batch_respects_member_limit(self):
        from apps.dats.index import DatEntry
        from apps.library.importing import import_source

        source = self._source_zip()
        entry = DatEntry(
            self.package_name,
            "GAME.EXE",
            "",
            crc="",
            dat_id=self.dat.pk,
        )
        with override_settings(PRESERVARR_MAX_ARCHIVE_MEMBERS=2):
            result = import_source(
                source,
                self.game,
                platform=self.platform,
                resolved_entry=entry,
                scan=False,
            )

        self.assertEqual(result.written, [])
        self.assertTrue(
            any("too many files" in error for error in result.errors)
        )


class FolderImportTests(TestCase):
    def setUp(self):
        import tempfile as _tempfile
        import zlib

        self.tmp = _tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.incoming = self.base / "incoming"
        self.incoming.mkdir()
        self.override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        from apps.dats.models import DatFile, DatGame

        self.platforms = []
        self.games = []
        specs = [
            ("Folder NES", ".nes", "nes", "NES Game (USA)", b"nes-rom"),
            ("Folder SNES", ".sfc", "snes", "SNES Game (USA)", b"snes-rom"),
        ]
        for name, extension, folder, title, payload in specs:
            platform = Platform.objects.create(
                name=name,
                extensions=extension,
                folder_name=folder,
                import_format="zip",
                compression_level=1,
            )
            dat = DatFile.objects.create(platform=platform, name=name)
            DatGame.objects.create(
                dat=dat,
                name=title,
                rom_name=f"{title}{extension}",
                crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
            )
            game = Game.objects.create(title=title, platform=platform)
            (self.incoming / f"{title}{extension}").write_bytes(payload)
            self.platforms.append(platform)
            self.games.append(game)

        (self.incoming / "Unknown Game.nes").write_bytes(b"unknown-rom")

    def test_mixed_folder_imports_each_platform_by_crc(self):
        from apps.library.folder_import import import_folder

        result = import_folder(self.incoming)

        self.assertIsNone(result["error"])
        self.assertEqual(result["checked"], 3)
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["unmatched"], 1)
        self.assertEqual(result["failed"], 0)
        for game in self.games:
            self.assertTrue(game.files.exists(), game.title)
            self.assertEqual(game.files.first().validation, "valid")

    def test_folder_import_archive_streams_only_matched_member(self):
        import zipfile
        from unittest.mock import patch

        from apps.library import folder_import as folder_module
        from apps.library import importing
        from apps.library.folder_import import import_folder

        source = self.incoming / "NES Game (USA).nes"
        payload = source.read_bytes()
        source.unlink()
        archive_path = self.incoming / "NES Game (USA).zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("wrapper/NES Game (USA).nes", payload)
            archive.writestr("wrapper/Unrelated Game (USA).nes", b"other-rom")

        original_stream = importing._iter_zip_payloads
        targets = []

        def recording_stream(source, platform, target=None):
            targets.append(target)
            return original_stream(source, platform, target=target)

        original_import = folder_module.import_source
        calls = []

        def recording_import(*args, **kwargs):
            calls.append(kwargs)
            return original_import(*args, **kwargs)

        with patch(
            "apps.library.importing._iter_zip_payloads",
            side_effect=recording_stream,
        ), patch(
            "apps.library.importing.tempfile.mkdtemp"
        ) as make_temp, patch(
            "apps.library.folder_import.import_source",
            side_effect=recording_import,
        ):
            result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 2)
        self.assertEqual(targets, ["wrapper/NES Game (USA).nes"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call["resolved_entry"] for call in calls))
        self.assertTrue(all(call["selected_payload"] for call in calls))
        make_temp.assert_not_called()
        self.assertFalse(
            list((self.base).glob("preservarr-import-*"))
        )

    def test_folder_import_skips_region_when_variant_is_already_owned(self):
        import zlib

        from apps.dats.models import DatFile, DatGame
        from apps.library.folder_import import import_folder

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = ["usa", "europe"]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        platform = Platform.objects.create(
            name="Variant NES",
            extensions=".nes",
            folder_name="variant-nes",
            import_format="zip",
            compression_level=1,
        )
        dat = DatFile.objects.create(platform=platform, name="Variant NES")
        usa_title = "Same Game (USA)"
        usa_payload = b"usa-variant-rom"
        DatGame.objects.create(
            dat=dat,
            name=usa_title,
            rom_name=f"{usa_title}.nes",
            crc=f"{zlib.crc32(usa_payload) & 0xFFFFFFFF:08X}",
        )
        europe_title = "Same Game (Europe)"
        DatGame.objects.create(
            dat=dat,
            name=europe_title,
            rom_name=f"{europe_title}.nes",
            crc="00000001",
        )
        europe = Game.objects.create(
            title=europe_title,
            platform=platform,
            region=Game.Region.EUROPE,
            variant_group="Same Game",
            status=Game.Status.OWNED,
        )
        usa = Game.objects.create(
            title=usa_title,
            platform=platform,
            region=Game.Region.USA,
            variant_group="Same Game",
        )
        root = RootFolder.objects.create(
            path=str(self.base / "variant-library"), platform=platform
        )
        GameFile.objects.create(
            root=root,
            game=europe,
            relative_path="Same Game (Europe).nes",
            file_name="Same Game (Europe).nes",
        )
        variant_incoming = self.base / "variant-incoming"
        variant_incoming.mkdir()
        (variant_incoming / f"{usa_title}.nes").write_bytes(usa_payload)

        result = import_folder(variant_incoming)

        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["unmatched"], 1)
        self.assertFalse(usa.files.exists())
        self.assertEqual(europe.files.count(), 1)

    def test_folder_import_skips_other_revision_of_owned_game(self):
        import zlib

        from apps.dats.models import DatFile, DatGame
        from apps.library.folder_import import import_folder

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = ["usa", "europe"]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        platform = Platform.objects.create(
            name="Revision NES",
            extensions=".nes",
            folder_name="revision-nes",
            import_format="zip",
            compression_level=1,
        )
        dat = DatFile.objects.create(platform=platform, name="Revision NES")
        proto3_title = "Version Game (Europe) (Proto 3)"
        proto3_payload = b"europe-proto-3"
        DatGame.objects.create(
            dat=dat,
            name=proto3_title,
            rom_name=f"{proto3_title}.nes",
            crc=f"{zlib.crc32(proto3_payload) & 0xFFFFFFFF:08X}",
        )
        game = Game.objects.create(
            title="Version Game",
            platform=platform,
            region=Game.Region.EUROPE,
            status=Game.Status.OWNED,
        )
        root = RootFolder.objects.create(
            path=str(self.base / "revision-library"), platform=platform
        )
        GameFile.objects.create(
            root=root,
            game=game,
            relative_path="Version Game (Europe) (Proto 1).zip",
            file_name="Version Game (Europe) (Proto 1).zip",
        )
        revision_incoming = self.base / "revision-incoming"
        revision_incoming.mkdir()
        (revision_incoming / f"{proto3_title}.nes").write_bytes(
            proto3_payload
        )

        result = import_folder(revision_incoming)

        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(game.files.count(), 1)

    def test_folder_import_allows_missing_disc_of_owned_set(self):
        import zlib

        from apps.dats.models import DatFile, DatGame
        from apps.library.folder_import import import_folder

        platform = Platform.objects.create(
            name="Disc NES",
            extensions=".nes",
            folder_name="disc-nes",
            import_format="zip",
            compression_level=1,
        )
        dat = DatFile.objects.create(platform=platform, name="Disc NES")
        disc1_title = "Disc Game (USA) (Disc 1)"
        disc2_title = "Disc Game (USA) (Disc 2)"
        disc2_payload = b"disc-two-rom"
        DatGame.objects.create(
            dat=dat,
            name=disc1_title,
            rom_name=f"{disc1_title}.nes",
            crc="00000001",
        )
        DatGame.objects.create(
            dat=dat,
            name=disc2_title,
            rom_name=f"{disc2_title}.nes",
            crc=f"{zlib.crc32(disc2_payload) & 0xFFFFFFFF:08X}",
        )
        game = Game.objects.create(
            title="Disc Game",
            platform=platform,
            region=Game.Region.USA,
            status=Game.Status.OWNED,
        )
        root = RootFolder.objects.create(
            path=str(self.base / "disc-library"), platform=platform
        )
        GameFile.objects.create(
            root=root,
            game=game,
            relative_path="Disc Game (USA) (Disc 1).zip",
            file_name="Disc Game (USA) (Disc 1).zip",
        )
        disc_incoming = self.base / "disc-incoming"
        disc_incoming.mkdir()
        (disc_incoming / f"{disc2_title}.nes").write_bytes(disc2_payload)

        result = import_folder(disc_incoming)

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(game.files.count(), 2)

    def test_folder_import_does_not_rescan_the_whole_platform(self):
        from apps.library.folder_import import import_folder

        (self.incoming / "Extra Unindexed.nes").write_bytes(b"extra")

        with patch("apps.library.services.scan_root") as full_scan:
            result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 2)
        full_scan.assert_not_called()
        self.assertFalse(
            GameFile.objects.filter(file_name="Extra Unindexed.nes").exists()
        )

    def test_symlinked_files_in_the_import_folder_are_imported(self):
        from apps.library.folder_import import import_folder

        source = self.incoming / "NES Game (USA).nes"
        external = self.base / "external-rom.nes"
        source.rename(external)
        source.symlink_to(external)

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 2)
        self.assertTrue(self.games[0].files.exists())

    def test_unmatched_files_are_reported_to_the_callback(self):
        from apps.library.folder_import import import_folder

        items = []
        result = import_folder(self.incoming, on_item=items.append)

        self.assertEqual(result["unmatched"], 1)
        unmatched = [
            item for item in items if item["file"] == "Unknown Game.nes"
        ]
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(unmatched[0]["status"], "unmatched")
        self.assertEqual(unmatched[0]["message"], "No DAT match")

    def test_similar_dat_entry_missing_from_catalogue_is_not_merged(self):
        import zlib

        from apps.dats.models import DatGame

        game = self.games[0]
        payload = b"tengen-rom"
        variant_title = f"{game.title} (Tengen)"
        DatGame.objects.create(
            dat=game.platform.dat_file,
            name=variant_title,
            rom_name=f"{variant_title}.nes",
            crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
        )
        (self.incoming / f"{variant_title}.nes").write_bytes(payload)

        from apps.library.folder_import import import_folder

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["unmatched"], 2)
        self.assertEqual(game.files.count(), 1)
        self.assertTrue(
            game.files.first().file_name.startswith(f"{game.title}.")
        )

    def test_edition_entry_missing_from_catalogue_is_not_merged(self):
        import zlib

        from apps.dats.models import DatGame

        game = self.games[0]
        payload = b"retro-bit-rom"
        edition_title = f"{game.title} (Retro-Bit Generations)"
        DatGame.objects.create(
            dat=game.platform.dat_file,
            name=edition_title,
            rom_name=f"{edition_title}.nes",
            crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
        )
        (self.incoming / f"{edition_title}.nes").write_bytes(payload)

        from apps.library.folder_import import import_folder

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["unmatched"], 2)
        self.assertEqual(game.files.count(), 1)
        self.assertTrue(
            game.files.first().file_name.startswith(f"{game.title}.")
        )

    def test_missing_catalogue_game_is_not_created(self):
        from apps.library.folder_import import import_folder

        title = self.games[0].title
        platform = self.games[0].platform
        self.games[0].delete()

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["unmatched"], 2)
        self.assertFalse(
            Game.objects.filter(platform=platform, title=title).exists()
        )

    def test_import_folder_skips_processed_paths(self):
        from apps.library.folder_import import import_folder

        skipped = self.incoming / "NES Game (USA).nes"

        result = import_folder(
            self.incoming, skip_paths={str(skipped)}
        )

        self.assertEqual(result["checked"], 3)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["imported"], 1)
        self.assertFalse(self.games[0].files.exists())
        self.assertTrue(self.games[1].files.exists())

    def test_folder_import_uses_targeted_database_lookups(self):
        import zlib
        from unittest.mock import patch

        from apps.dats.models import DatGame
        from apps.library.folder_import import import_folder
        from apps.library.verification import DatVerifier

        extra_payload = b"nes-rom-second"
        extra_title = "Second NES Game (USA)"
        DatGame.objects.create(
            dat=self.games[0].platform.dat_file,
            name=extra_title,
            rom_name=f"{extra_title}.nes",
            crc=f"{zlib.crc32(extra_payload) & 0xFFFFFFFF:08X}",
        )
        Game.objects.create(
            title=extra_title, platform=self.games[0].platform
        )
        (self.incoming / f"{extra_title}.nes").write_bytes(extra_payload)

        with patch(
            "apps.library.importing.DatVerifier",
            wraps=DatVerifier,
        ) as verifier:
            result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 3)
        # Folder imports resolve the DAT entry and game by CRC using targeted
        # database lookups instead of loading full platform tables.
        self.assertEqual(verifier.call_count, 2)

    def test_verifier_uses_database_crc_lookup(self):
        from apps.dats.models import DatGame
        from apps.library.verification import DatVerifier

        platform = self.games[0].platform
        known_crc = DatGame.objects.filter(
            name="NES Game (USA)"
        ).values_list("crc", flat=True).get()
        verifier = DatVerifier(platform)
        entry = verifier.lookup(known_crc)
        self.assertEqual(entry[0], "NES Game (USA)")

    def test_folder_import_reports_only_completed_paths(self):
        from apps.library.folder_import import import_folder

        broken = self.incoming / "Broken Game.zip"
        broken.write_bytes(b"not a zip")
        completed = []

        result = import_folder(
            self.incoming, on_path_done=completed.append
        )

        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["unmatched"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertIn(str(self.incoming / "NES Game (USA).nes"), completed)
        self.assertIn(str(self.incoming / "Unknown Game.nes"), completed)
        self.assertNotIn(str(broken), completed)

    def test_folder_import_matches_headerless_nes_payload(self):
        import zlib

        from apps.dats.models import DatFile, DatGame
        from apps.library.folder_import import import_folder

        payload = b"headerless-nes-rom"
        platform = Platform.objects.create(
            name="Folder Headerless NES",
            extensions=".nes",
            folder_name="nes-headerless",
            import_format="zip",
            compression_level=1,
        )
        dat = DatFile.objects.create(platform=platform, name="NES Headerless")
        title = "Headerless Game (USA)"
        DatGame.objects.create(
            dat=dat,
            name=title,
            rom_name=f"{title}.nes",
            crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
        )
        game = Game.objects.create(title=title, platform=platform)
        header = b"\x4e\x45\x53\x1a" + (b"\x00" * 12)
        source = self.incoming / f"{title}.nes"
        source.write_bytes(header + payload)

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 3)
        game_file = game.files.get()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)

    def test_verifier_queries_only_requested_crcs_and_bounds_cache(self):
        import zlib

        from django.test.utils import CaptureQueriesContext

        from apps.dats.models import DatGame
        from apps.library.verification import DatVerifier

        platform = self.games[0].platform
        for index in range(5):
            data = f"lazy-extra-{index}".encode()
            title = f"Lazy Game {index} (USA)"
            DatGame.objects.create(
                dat=platform.dat_file,
                name=title,
                rom_name=f"{title}.nes",
                crc=f"{zlib.crc32(data) & 0xFFFFFFFF:08X}",
            )
        verifier = DatVerifier(platform, cache_size=2)
        known_crc = DatGame.objects.filter(
            name="NES Game (USA)"
        ).values_list("crc", flat=True).get()

        with CaptureQueriesContext(connection) as queries:
            entry = verifier.lookup(known_crc)
        self.assertEqual(entry[0], "NES Game (USA)")
        self.assertEqual(len(queries), 1)
        self.assertEqual(len(verifier._cache), 1)

        # Repeated lookups hit the bounded cache.
        with CaptureQueriesContext(connection) as queries:
            verifier.lookup(known_crc)
        self.assertEqual(len(queries), 0)

        for index in range(5):
            crc = DatGame.objects.filter(
                name=f"Lazy Game {index} (USA)"
            ).values_list("crc", flat=True).get()
            verifier.lookup(crc)
        self.assertLessEqual(len(verifier._cache), 2)


class SharedCrcFolderImportTests(TestCase):
    def test_shared_crc_matches_keep_every_affected_machine(self):
        from apps.dats.models import DatFile, DatGame
        from apps.library.folder_import import _dat_matches_for_path

        platform = Platform.objects.create(
            name="Shared CRC Arcade", slug="shared-crc-arcade", managed=True
        )
        dat = DatFile.objects.create(
            platform=platform, name="Shared CRC DAT", is_primary=True
        )
        for machine in ("aristmk6", "100lions", "50lions"):
            DatGame.objects.create(
                dat=dat,
                name=machine,
                rom_name="common.rom",
                crc="AAAAAAAA",
            )

        matches = _dat_matches_for_path(["AAAAAAAA"])
        self.assertEqual(
            {entry.name for _platform_id, entry in matches},
            {"aristmk6", "100lions", "50lions"},
        )


class ImportWorkflowTests(TestCase):
    def setUp(self):
        import tempfile as _tempfile
        import zlib

        self.tmp = _tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.incoming = self.base / "incoming"
        self.incoming.mkdir()
        self.override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
            PRESERVARR_WATCH_INTERVAL=10,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        from apps.dats.models import DatFile, DatGame

        payload = b"workflow-rom"
        self.platform = Platform.objects.create(
            name="Workflow Platform",
            extensions=".nes",
            folder_name="workflow",
            import_format="zip",
            compression_level=1,
        )
        dat = DatFile.objects.create(
            platform=self.platform, name="Workflow", is_primary=True
        )
        DatGame.objects.create(
            dat=dat,
            name="Workflow Game (USA)",
            rom_name="Workflow Game (USA).nes",
            crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
        )
        self.game = Game.objects.create(
            title="Workflow Game (USA)", platform=self.platform
        )
        self.source = self.incoming / "Workflow Game (USA).nes"
        self.source.write_bytes(payload)

    def test_match_index_payload_reuses_verified_crc_without_reading_payload(
        self,
    ):
        from apps.dats.index import DatIndex
        from apps.dats.models import DatGame
        from apps.library.importing import _match_index_payload

        known_crc = (
            DatGame.objects.filter(name="Workflow Game (USA)")
            .values_list("crc", flat=True)
            .get()
        )
        matched = _match_index_payload(
            Path("/does/not/exist/renamed-download.bin"),
            DatIndex.for_platform(self.platform),
            known_crc=known_crc.lower(),
        )

        self.assertEqual(matched.name, "Workflow Game (USA)")

    def test_preview_reports_ready_without_writing(self):
        from apps.library.folder_import import import_folder

        result = import_folder(self.incoming, dry_run=True)

        self.assertEqual(result["ready"], 1)
        self.assertEqual(result["imported"], 0)
        self.assertFalse(self.game.files.exists())
        self.assertTrue(self.source.exists())

    def test_second_preview_reports_the_duplicate(self):
        from apps.library.folder_import import import_folder

        import_folder(self.incoming)
        result = import_folder(self.incoming, dry_run=True)

        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["ready"], 0)

    def test_custom_name_pattern_changes_the_destination(self):
        from apps.core.models import AppSetting
        from apps.library.folder_import import import_folder

        setting = AppSetting.get_solo()
        setting.import_name_pattern = "{platform} - {title}"
        setting.save(update_fields=["import_name_pattern"])

        import_folder(self.incoming)

        game_file = self.game.files.get()
        self.assertIn("Workflow Platform - Workflow Game", game_file.file_name)

    def test_import_priority_breaks_platform_ties(self):
        import zlib

        from apps.dats.models import DatFile, DatGame
        from apps.library.folder_import import _match_sort_key

        payload = b"tie-rom"
        other = Platform.objects.create(
            name="Other Platform",
            extensions=".nes",
            import_priority=10,
        )
        dat = DatFile.objects.create(
            platform=other, name="Other", is_primary=True
        )
        entry = DatGame.objects.create(
            dat=dat,
            name="Tie Game",
            rom_name="Tie Game.nes",
            crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
        )
        from types import SimpleNamespace

        payload_obj = SimpleNamespace(name="Tie Game.nes")
        self.assertLess(
            _match_sort_key((other, entry, payload_obj)),
            _match_sort_key((self.platform, entry, payload_obj)),
        )

    def test_watch_folder_queues_one_import(self):
        from apps.core.models import AppSetting, BackgroundJob
        from apps.library.watcher import scan_watch_folders

        setting = AppSetting.get_solo()
        setting.watch_folder_enabled = True
        setting.watch_folder_path = str(self.incoming)
        setting.save(
            update_fields=["watch_folder_enabled", "watch_folder_path"]
        )

        self.assertEqual(scan_watch_folders(), 1)
        self.assertEqual(scan_watch_folders(), 0)
        job = BackgroundJob.objects.get(kind=BackgroundJob.Kind.IMPORT)
        self.assertTrue(job.data["watch_folder"])
        self.assertIsNone(job.user)

    def test_watch_sources_are_moved_after_import(self):
        from apps.core.tasks import _move_watch_sources
        from apps.library.folder_import import import_folder

        result = import_folder(self.incoming)
        self.assertEqual(result["imported"], 1)
        items = [
            {"status": "imported", "path": str(self.source)}
        ]

        moved = _move_watch_sources(
            self.incoming, items, "_processed"
        )

        self.assertEqual(moved, 1)
        self.assertTrue(
            (self.incoming / "_processed" / self.source.name).is_file()
        )

    def test_folder_import_job_stores_items_as_rows_with_checkpoint_flag(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )

        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        item = ImportItem.objects.get(job=job)
        self.assertEqual(item.job_id, job.pk)
        self.assertEqual(item.file_name, self.source.name)
        self.assertEqual(item.path, str(self.source))
        self.assertIn(self.source.name.replace(".nes", ""), item.destination)
        self.assertEqual(item.status, ImportItem.Status.IMPORTED)
        self.assertTrue(item.processed)
        self.assertNotIn("items", job.data)
        self.assertNotIn("processed", job.data)
        self.assertEqual(job.data["imported"], 1)

    def test_folder_import_records_skip_reason_for_existing_target(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        first = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        _run_folder_import(first.pk)
        GameFile.objects.all().delete()

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.data["skipped"], 1)
        item = ImportItem.objects.get(job=job, status=ImportItem.Status.SKIPPED)
        self.assertIn("already exists", item.message)
        self.assertTrue(item.destination)

    def test_folder_import_ignores_unmatched_entries_in_history(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        unknown = self.incoming / "Unknown Game.nes"
        unknown.write_bytes(b"unknown-rom")
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )

        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.data["imported"], 1)
        self.assertEqual(job.data["unmatched"], 1)
        self.assertTrue(
            ImportItem.objects.filter(
                job=job, status=ImportItem.Status.IMPORTED
            ).exists()
        )
        self.assertFalse(
            ImportItem.objects.filter(job=job, path=str(unknown)).exists()
        )
        self.assertFalse(
            ImportItem.objects.filter(
                job=job, status=ImportItem.Status.UNMATCHED
            ).exists()
        )

    def test_folder_import_ignores_duplicate_entries_in_history(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        import_folder_job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        _run_folder_import(import_folder_job.pk)

        duplicate_job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        _run_folder_import(duplicate_job.pk)

        duplicate_job.refresh_from_db()
        self.assertEqual(duplicate_job.data["duplicates"], 1)
        self.assertEqual(duplicate_job.data["imported"], 0)
        self.assertFalse(
            ImportItem.objects.filter(job=duplicate_job).exists()
        )

    def test_preview_job_does_not_store_per_file_history(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={
                "path": str(self.incoming),
                "mode": "copy",
                "dry_run": True,
            },
        )

        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.data["ready"], 1)
        self.assertFalse(ImportItem.objects.filter(job=job).exists())

    def test_folder_import_resume_uses_path_checkpoint(self):
        from apps.core.models import BackgroundJob, ImportCheckpoint
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        ImportCheckpoint.objects.create(
            job=job,
            path=str(self.source),
        )

        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.data["skipped"], 1)
        self.assertEqual(job.data["imported"], 0)
        self.assertFalse(self.game.files.exists())

    def test_folder_import_does_not_skip_from_history_rows_alone(self):
        from apps.core.models import BackgroundJob, ImportCheckpoint, ImportItem
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        ImportItem.objects.create(
            job=job,
            path=str(self.source),
            file_name=self.source.name,
            status=ImportItem.Status.IMPORTED,
            processed=True,
        )

        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.data["skipped"], 0)
        self.assertEqual(job.data["imported"], 1)
        self.assertTrue(self.game.files.exists())
        self.assertFalse(
            ImportCheckpoint.objects.filter(job=job).exists()
        )

    def test_folder_import_shared_source_keeps_every_action_row(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )

        def fake_import(
            path,
            on_item=None,
            on_path_done=None,
            **kwargs,
        ):
            for game, platform, destination in (
                ("First Game", "NES", "/library/nes/first.zip"),
                ("Second Game", "SNES", "/library/snes/second.zip"),
            ):
                on_item(
                    {
                        "file": self.source.name,
                        "path": str(self.source),
                        "destination": destination,
                        "game": game,
                        "platform": platform,
                        "status": "imported",
                        "message": "",
                    }
                )
            on_path_done(str(self.source))
            return {
                "checked": 1,
                "imported": 2,
                "skipped": 0,
                "unmatched": 0,
                "failed": 0,
                "ready": 0,
                "duplicates": 0,
                "auto_completed": 0,
                "error": None,
                "errors": [],
                "warnings": [],
                "playlists": [],
                "dry_run": False,
            }

        with patch(
            "apps.library.folder_import.import_folder",
            side_effect=fake_import,
        ):
            _run_folder_import(job.pk)

        rows = ImportItem.objects.filter(
            job=job,
            path=str(self.source),
            status=ImportItem.Status.IMPORTED,
        )
        self.assertEqual(
            set(rows.values_list("game", "platform")),
            {("First Game", "NES"), ("Second Game", "SNES")},
        )
        job.refresh_from_db()
        self.assertEqual(job.data["imported"], 2)

    def test_folder_import_retry_replays_shared_path_and_keeps_actions(self):
        from apps.core.models import BackgroundJob, ImportCheckpoint, ImportItem
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )
        source = str(self.source)

        def item(game, platform, destination, status="imported"):
            return {
                "file": self.source.name,
                "path": source,
                "destination": destination,
                "game": game,
                "platform": platform,
                "status": status,
                "message": "",
            }

        def first_import(
            path, on_item=None, on_path_done=None, **kwargs
        ):
            on_item(item("First Game", "NES", "/nes/first.zip"))
            raise RuntimeError("interrupted mid-file")

        with patch(
            "apps.library.folder_import.import_folder",
            side_effect=first_import,
        ):
            _run_folder_import(job.pk)

        self.assertFalse(
            ImportCheckpoint.objects.filter(job=job, path=source).exists()
        )
        seen_skip_paths = []

        def second_import(
            path,
            on_item=None,
            on_path_done=None,
            skip_paths=None,
            **kwargs,
        ):
            seen_skip_paths.append(set(skip_paths or set()))
            on_item(
                item(
                    "First Game",
                    "NES",
                    "/nes/first.zip",
                    status="duplicate",
                )
            )
            on_item(item("Second Game", "SNES", "/snes/second.zip"))
            on_path_done(source)
            return {
                "checked": 1,
                "imported": 1,
                "skipped": 0,
                "unmatched": 0,
                "failed": 0,
                "ready": 0,
                "duplicates": 1,
                "auto_completed": 0,
                "error": None,
                "errors": [],
                "warnings": [],
                "playlists": [],
                "dry_run": False,
            }

        with patch(
            "apps.library.folder_import.import_folder",
            side_effect=second_import,
        ):
            _run_folder_import(job.pk)

        self.assertEqual(seen_skip_paths, [set()])
        rows = ImportItem.objects.filter(
            job=job,
            path=source,
            status=ImportItem.Status.IMPORTED,
        )
        self.assertEqual(
            set(rows.values_list("game", "platform")),
            {("First Game", "NES"), ("Second Game", "SNES")},
        )

    def test_folder_import_failed_path_does_not_advance_checkpoint(self):
        from apps.core.models import (
            BackgroundJob,
            ImportCheckpoint,
            ImportItem,
        )
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )

        def interrupted_import(
            path,
            on_item=None,
            on_path_done=None,
            **kwargs,
        ):
            on_item(
                {
                    "file": self.source.name,
                    "path": str(self.source),
                    "destination": "/library/workflow/game.zip",
                    "game": self.game.title,
                    "platform": self.platform.name,
                    "status": "imported",
                    "message": "",
                }
            )
            on_item(
                {
                    "file": "Broken Game.zip",
                    "path": str(self.incoming / "Broken Game.zip"),
                    "destination": "",
                    "game": "",
                    "platform": "",
                    "status": "failed",
                    "message": "not a zip",
                }
            )
            on_path_done(str(self.source))
            raise RuntimeError("interrupted")

        with patch(
            "apps.library.folder_import.import_folder",
            side_effect=interrupted_import,
        ):
            _run_folder_import(job.pk)

        self.assertTrue(
            ImportCheckpoint.objects.filter(
                job=job, path=str(self.source)
            ).exists()
        )
        self.assertTrue(
            ImportItem.objects.filter(
                job=job,
                path=str(self.source),
                status=ImportItem.Status.IMPORTED,
            ).exists()
        )

    def test_folder_import_failed_item_stays_unprocessed_for_retry(self):
        from apps.core.models import BackgroundJob, ImportCheckpoint, ImportItem
        from apps.core.tasks import _run_folder_import

        broken = self.incoming / "Broken Game.zip"
        broken.write_bytes(b"not a zip")
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={"path": str(self.incoming), "mode": "copy"},
        )

        _run_folder_import(job.pk)

        item = ImportItem.objects.get(job=job, file_name=broken.name)
        self.assertEqual(item.status, ImportItem.Status.FAILED)
        self.assertFalse(item.processed)
        imported = ImportItem.objects.get(
            job=job, file_name=self.source.name
        )
        self.assertTrue(imported.processed)
        self.assertFalse(
            ImportCheckpoint.objects.filter(job=job).exists()
        )

    def test_folder_import_counts_auto_completed_sets(self):
        from apps.library.folder_import import import_folder

        def fake_index(
            root, paths, *, on_auto_complete=None, **kwargs
        ):
            if on_auto_complete is not None:
                on_auto_complete({self.game.pk})
            return len(paths)

        with patch(
            "apps.library.folder_import.index_library_files",
            side_effect=fake_index,
        ):
            result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["auto_completed"], 1)

    def test_watch_job_moves_imported_sources_from_item_rows(self):
        from apps.core.models import BackgroundJob, ImportItem
        from apps.core.tasks import _run_folder_import

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
            data={
                "path": str(self.incoming),
                "mode": "copy",
                "watch_folder": True,
            },
        )

        _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertIn(
            "source file moved to the processed folder", job.message
        )
        self.assertFalse(self.source.exists())
        self.assertTrue(
            (self.incoming / "_processed" / self.source.name).is_file()
        )
        self.assertTrue(
            ImportItem.objects.filter(
                job=job, status=ImportItem.Status.IMPORTED
            ).exists()
        )
        moved = ImportItem.objects.get(
            job=job, status=ImportItem.Status.MOVED
        )
        self.assertEqual(moved.path, str(self.source))
        self.assertTrue(moved.destination.endswith(self.source.name))
        self.assertTrue(
            Path(moved.destination).is_file()
        )


class FileListViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="files-user", password="secret"
        )
        self.client.force_login(self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.platform = Platform.objects.create(name="Files SNES")
        self.game = Game.objects.create(
            title="Files Game", platform=self.platform
        )
        self.root = RootFolder.objects.create(
            path=self.tmp.name, platform=self.platform
        )
        self.file_path = Path(self.tmp.name) / "Files Game.sfc"
        self.file_path.write_bytes(b"rom")
        self.game_file = GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path="Files Game.sfc",
            file_name="Files Game.sfc",
            size_bytes=1024,
        )

    def test_file_list_uses_icon_delete_and_no_primary_column(self):
        response = self.client.get(reverse("library:files"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<th>Primary</th>")
        self.assertContains(response, "icon-action danger")
        self.assertContains(response, 'data-tooltip="Delete from disk"')
        self.assertContains(
            response,
            f'href="/library/files/{self.game_file.pk}/delete-disk/"',
        )
        self.assertContains(response, 'data-tooltip="Remove from catalogue"')
        self.assertNotContains(response, 'title="Delete"')
        self.assertNotContains(response, ">Delete</a>")
        self.assertContains(response, "data-bulk-bar")
        self.assertContains(response, "data-bulk-select")

    def test_delete_keeps_platform_filter_when_entries_remain(self):
        GameFile.objects.create(
            root=self.root,
            relative_path="Second Game.sfc",
            file_name="Second Game.sfc",
        )
        next_url = f"{reverse('library:files')}?platform={self.platform.pk}"

        response = self.client.post(
            reverse("library:file_disk_delete", args=[self.game_file.pk]),
            {"next": next_url},
        )

        self.assertRedirects(
            response, next_url, fetch_redirect_response=False
        )

    def test_delete_clears_platform_filter_when_last_entry_is_deleted(self):
        next_url = f"{reverse('library:files')}?platform={self.platform.pk}"

        response = self.client.post(
            reverse("library:file_disk_delete", args=[self.game_file.pk]),
            {"next": next_url},
        )

        self.assertRedirects(
            response,
            reverse("library:files"),
            fetch_redirect_response=False,
        )

    def test_bulk_delete_keeps_platform_filter_when_entries_remain(self):
        second = GameFile.objects.create(
            root=self.root,
            relative_path="Second Game.sfc",
            file_name="Second Game.sfc",
        )
        next_url = f"{reverse('library:files')}?platform={self.platform.pk}"

        response = self.client.post(
            reverse("library:files_bulk_delete"),
            {"ids": [self.game_file.pk], "next": next_url},
        )

        self.assertRedirects(
            response, next_url, fetch_redirect_response=False
        )
        self.assertTrue(GameFile.objects.filter(pk=second.pk).exists())

    def test_bulk_delete_clears_platform_filter_when_all_entries_go(self):
        next_url = f"{reverse('library:files')}?platform={self.platform.pk}"

        response = self.client.post(
            reverse("library:files_bulk_delete"),
            {"ids": [self.game_file.pk], "next": next_url},
        )

        self.assertRedirects(
            response,
            reverse("library:files"),
            fetch_redirect_response=False,
        )

    def test_file_list_search_uses_game_title(self):
        response = self.client.get(
            reverse("library:files"), {"q": "Files Game"}
        )

        self.assertContains(response, "Files Game.sfc")

    def test_file_list_can_filter_by_platform(self):
        other = Platform.objects.create(name="Files Genesis")
        other_root = RootFolder.objects.create(
            path=str(Path(self.tmp.name) / "genesis"), platform=other
        )
        GameFile.objects.create(
            root=other_root,
            relative_path="Other Game.md",
            file_name="Other Game.md",
        )

        response = self.client.get(
            reverse("library:files"), {"platform": other.pk}
        )

        self.assertContains(response, "Other Game.md")
        self.assertNotContains(response, "Files Game.sfc")
        self.assertContains(response, "All platforms")
        self.assertEqual(response.context["filter_value"], str(other.pk))

    def test_delete_disk_removes_file_and_record(self):
        response = self.client.post(
            reverse("library:file_disk_delete", args=[self.game_file.pk])
        )

        self.assertRedirects(response, reverse("library:files"))
        self.assertFalse(self.file_path.exists())
        self.assertFalse(
            GameFile.objects.filter(pk=self.game_file.pk).exists()
        )

    def test_bulk_delete_removes_records(self):
        response = self.client.post(
            reverse("library:files_bulk_delete"),
            {"ids": [self.game_file.pk]},
        )

        self.assertRedirects(response, reverse("library:files"))
        self.assertTrue(self.file_path.exists())
        self.assertFalse(
            GameFile.objects.filter(pk=self.game_file.pk).exists()
        )

    def test_bulk_delete_disk_removes_files_and_records(self):
        response = self.client.post(
            reverse("library:files_bulk_disk_delete"),
            {"ids": [self.game_file.pk]},
        )

        self.assertRedirects(response, reverse("library:files"))
        self.assertFalse(self.file_path.exists())
        self.assertFalse(
            GameFile.objects.filter(pk=self.game_file.pk).exists()
        )


class UnmatchedFileViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="unmatched-user", password="secret"
        )
        self.client.force_login(self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.platform = Platform.objects.create(name="Unmatched NES")
        self.game = Game.objects.create(
            title="Matched Game", platform=self.platform
        )
        self.root = RootFolder.objects.create(
            path=self.tmp.name, platform=self.platform
        )
        self.matched_path = Path(self.tmp.name) / "Matched Game.nes"
        self.matched_path.write_bytes(b"matched")
        self.unmatched_path = Path(self.tmp.name) / "Lost Game.nes"
        self.unmatched_path.write_bytes(b"lost")
        GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path="Matched Game.nes",
            file_name="Matched Game.nes",
        )
        self.unmatched = GameFile.objects.create(
            root=self.root,
            relative_path="Lost Game.nes",
            file_name="Lost Game.nes",
            validation=GameFile.Validation.INVALID,
            validation_note="CRC does not match any DAT entry.",
        )

    def test_unmatched_page_lists_only_unlinked_files(self):
        response = self.client.get(reverse("library:unmatched"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Lost Game.nes")
        self.assertNotContains(response, "Matched Game.nes")
        self.assertContains(response, 'data-tooltip="Delete from disk"')
        self.assertContains(
            response,
            f'href="/library/files/unmatched/{self.unmatched.pk}/delete-disk/"',
        )
        self.assertContains(response, 'data-tooltip="Remove from catalogue"')
        self.assertContains(response, 'data-tooltip="Ignore file"')
        self.assertNotContains(response, "Keep file, remove record")

    def test_unmatched_list_avoids_platform_n_plus_one_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        for index in range(5):
            GameFile.objects.create(
                root=self.root,
                relative_path=f"Extra Lost {index}.nes",
                file_name=f"Extra Lost {index}.nes",
            )

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("library:unmatched"))

        self.assertEqual(response.status_code, 200)
        platform_queries = [
            query["sql"]
            for query in queries.captured_queries
            if query["sql"].lstrip().startswith(
                'SELECT "platforms_platform"."id", '
                '"platforms_platform"."name"'
            )
        ]
        self.assertLessEqual(len(platform_queries), 1)

    def test_unmatched_delete_clears_platform_filter_when_last_entry_goes(self):
        next_url = (
            f"{reverse('library:unmatched')}?platform={self.platform.pk}"
        )

        response = self.client.post(
            reverse(
                "library:unmatched_disk_delete", args=[self.unmatched.pk]
            ),
            {"next": next_url},
        )

        self.assertRedirects(
            response,
            reverse("library:unmatched"),
            fetch_redirect_response=False,
        )

    def test_unmatched_list_can_filter_by_platform(self):
        other = Platform.objects.create(name="Unmatched Genesis")
        other_root = RootFolder.objects.create(
            path=str(Path(self.tmp.name) / "genesis"), platform=other
        )
        GameFile.objects.create(
            root=other_root,
            relative_path="Other Lost Game.md",
            file_name="Other Lost Game.md",
        )

        response = self.client.get(
            reverse("library:unmatched"), {"platform": other.pk}
        )

        self.assertContains(response, "Other Lost Game.md")
        self.assertNotContains(response, "Lost Game.nes")
        self.assertContains(response, "All platforms")
        self.assertEqual(response.context["filter_value"], str(other.pk))

    def test_ignore_hides_file_without_deleting_it(self):
        response = self.client.post(
            reverse("library:unmatched_ignore", args=[self.unmatched.pk])
        )

        self.assertRedirects(response, reverse("library:unmatched"))
        self.unmatched.refresh_from_db()
        self.assertTrue(self.unmatched.ignored)
        self.assertTrue(self.unmatched_path.exists())

        response = self.client.get(reverse("library:unmatched"))
        self.assertNotContains(response, "Lost Game.nes")
        self.assertContains(response, "Show ignored")

        response = self.client.get(
            reverse("library:unmatched"), {"ignored": "1"}
        )
        self.assertContains(response, "Lost Game.nes")
        self.assertContains(response, "Stop ignoring file")

    def test_unignore_restores_the_file_to_the_list(self):
        self.unmatched.ignored = True
        self.unmatched.save(update_fields=["ignored"])

        response = self.client.post(
            reverse("library:unmatched_unignore", args=[self.unmatched.pk])
        )

        self.assertRedirects(response, reverse("library:unmatched"))
        self.unmatched.refresh_from_db()
        self.assertFalse(self.unmatched.ignored)
        self.assertContains(
            self.client.get(reverse("library:unmatched")),
            "Lost Game.nes",
        )

    def test_ignore_requires_post(self):
        response = self.client.get(
            reverse("library:unmatched_ignore", args=[self.unmatched.pk])
        )
        self.assertEqual(response.status_code, 405)
        self.unmatched.refresh_from_db()
        self.assertFalse(self.unmatched.ignored)

    def test_delete_disk_removes_file_and_record(self):
        response = self.client.post(
            reverse("library:unmatched_disk_delete", args=[self.unmatched.pk])
        )

        self.assertRedirects(response, reverse("library:unmatched"))
        self.assertFalse(self.unmatched_path.exists())
        self.assertFalse(GameFile.objects.filter(pk=self.unmatched.pk).exists())
        self.assertTrue(self.matched_path.exists())

    def test_remove_record_keeps_file_on_disk(self):
        response = self.client.post(
            reverse(
                "library:unmatched_record_delete", args=[self.unmatched.pk]
            )
        )

        self.assertRedirects(response, reverse("library:unmatched"))
        self.assertTrue(self.unmatched_path.exists())
        self.assertFalse(GameFile.objects.filter(pk=self.unmatched.pk).exists())

    def test_bulk_delete_from_disk_removes_files_and_records(self):
        second_path = Path(self.tmp.name) / "Other Lost Game.nes"
        second_path.write_bytes(b"lost too")
        second = GameFile.objects.create(
            root=self.root,
            relative_path="Other Lost Game.nes",
            file_name="Other Lost Game.nes",
        )

        response = self.client.post(
            reverse("library:unmatched_bulk_disk_delete"),
            {"ids": [self.unmatched.pk, second.pk]},
        )

        self.assertRedirects(response, reverse("library:unmatched"))
        self.assertFalse(self.unmatched_path.exists())
        self.assertFalse(second_path.exists())
        self.assertFalse(
            GameFile.objects.filter(pk__in=[self.unmatched.pk, second.pk]).exists()
        )
        self.assertTrue(self.matched_path.exists())

    def test_bulk_remove_records_keeps_files_on_disk(self):
        response = self.client.post(
            reverse("library:unmatched_bulk_record_delete"),
            {"ids": [self.unmatched.pk]},
        )

        self.assertRedirects(response, reverse("library:unmatched"))
        self.assertTrue(self.unmatched_path.exists())
        self.assertFalse(GameFile.objects.filter(pk=self.unmatched.pk).exists())
        self.assertTrue(GameFile.objects.filter(root=self.root).exists())


class DuplicateCleanupTests(TestCase):
    def setUp(self):
        import tempfile as _tempfile

        self.tmp = _tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root_path = self.base / "library" / "cleanup-platform"
        self.root_path.mkdir(parents=True)
        override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.create(
            name="Cleanup Platform",
            extensions=".zip,.sfc",
            folder_name="cleanup-platform",
            import_format="zip",
            group_variants=True,
            group_game_versions=True,
            use_global_one_game_one_rom=True,
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = ["usa", "europe"]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        self.user = get_user_model().objects.create_user(
            username="cleanup-user", password="secret"
        )
        self.client.force_login(self.user)

    def _owned_game(self, title, region, filename, data=b"rom-data"):
        game = Game.objects.create(
            title=title,
            platform=self.platform,
            region=region,
            status=Game.Status.OWNED,
        )
        path = self.root_path / filename
        path.write_bytes(data)
        game_file = GameFile.objects.create(
            root=self.root,
            game=game,
            relative_path=filename,
            file_name=filename,
            size_bytes=len(data),
        )
        return game, game_file, path

    def test_preview_lists_lower_priority_region_for_deletion(self):
        usa, _usa_file, _ = self._owned_game(
            "Classic Game (USA)", Game.Region.USA, "Classic Game (USA).zip", b"usa"
        )
        europe, europe_file, _ = self._owned_game(
            "Classic Game (Europe)",
            Game.Region.EUROPE,
            "Classic Game (Europe).zip",
            b"europe-data",
        )

        response = self.client.get(
            reverse(
                "games:platform_duplicates_preview", args=[self.platform.pk]
            )
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["counts"]["games"], 1)
        self.assertEqual(data["counts"]["files"], 1)
        self.assertEqual(data["counts"]["bytes"], len(b"europe-data"))
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual(item["id"], europe.pk)
        self.assertEqual(item["keeper"]["id"], usa.pk)
        self.assertEqual(item["files"][0]["id"], europe_file.pk)
        self.assertIn("Classic Game (Europe).zip", item["files"][0]["path"])

    def test_apply_removes_duplicate_files_and_game(self):
        usa, _usa_file, usa_path = self._owned_game(
            "Classic Game (USA)", Game.Region.USA, "Classic Game (USA).zip"
        )
        europe, _europe_file, europe_path = self._owned_game(
            "Classic Game (Europe)",
            Game.Region.EUROPE,
            "Classic Game (Europe).zip",
        )

        response = self.client.post(
            reverse("games:platform_duplicates", args=[self.platform.pk])
        )

        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.assertTrue(usa_path.exists())
        self.assertFalse(europe_path.exists())
        self.assertTrue(Game.objects.filter(pk=usa.pk).exists())
        self.assertFalse(Game.objects.filter(pk=europe.pk).exists())
        self.assertEqual(GameFile.objects.filter(game=usa).count(), 1)
        self.assertFalse(GameFile.objects.filter(game_id=europe.pk).exists())

    def test_version_priority_keeps_higher_prototype(self):
        from apps.library.duplicates import build_duplicate_plan

        proto1, _file1, _ = self._owned_game(
            "Proto Game (Europe) (Proto 1)",
            Game.Region.EUROPE,
            "Proto Game (Europe) (Proto 1).zip",
        )
        proto3, _file3, _ = self._owned_game(
            "Proto Game (Europe) (Proto 3)",
            Game.Region.EUROPE,
            "Proto Game (Europe) (Proto 3).zip",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 1)
        self.assertEqual(plan["items"][0]["id"], proto1.pk)
        self.assertEqual(plan["items"][0]["keeper"]["id"], proto3.pk)

    def test_retail_release_wins_over_prototype(self):
        from apps.library.duplicates import build_duplicate_plan

        retail, _retail_file, _ = self._owned_game(
            "Edition Game (USA)", Game.Region.USA, "Edition Game (USA).zip"
        )
        proto, _proto_file, _ = self._owned_game(
            "Edition Game (USA) (Proto 1)",
            Game.Region.USA,
            "Edition Game (USA) (Proto 1).zip",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["items"][0]["id"], proto.pk)
        self.assertEqual(plan["items"][0]["keeper"]["id"], retail.pk)

    def test_no_duplicates_when_grouping_disabled(self):
        from apps.library.duplicates import build_duplicate_plan

        self.platform.group_variants = False
        self.platform.group_game_versions = False
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )
        self._owned_game(
            "Disabled Game (USA)", Game.Region.USA, "Disabled Game (USA).zip"
        )
        self._owned_game(
            "Disabled Game (Europe)",
            Game.Region.EUROPE,
            "Disabled Game (Europe).zip",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 0)
        self.assertEqual(plan["items"], [])

    def _add_file(self, game, filename, data=b"rom-data", crc32=""):
        path = self.root_path / filename
        path.write_bytes(data)
        game_file = GameFile.objects.create(
            root=self.root,
            game=game,
            relative_path=filename,
            file_name=filename,
            size_bytes=len(data),
            crc32=crc32,
        )
        return game_file, path

    def test_same_game_regional_files_keep_priority_region(self):
        game, _europe_file, europe_path = self._owned_game(
            "Battletoads",
            Game.Region.EUROPE,
            "Battletoads (Europe).zip",
            b"europe-data",
        )
        _brazil_file, brazil_path = self._add_file(
            game,
            "Battletoads (Brazil) (En,Pt-BR) (Conector) (Unl).zip",
            b"brazil-data",
        )
        _japan_file, japan_path = self._add_file(
            game,
            "Battletoads (Japan) (Columbus Circle).zip",
            b"japan-data",
        )

        preview = self.client.get(
            reverse(
                "games:platform_duplicates_preview", args=[self.platform.pk]
            )
        )

        self.assertEqual(preview.status_code, 200)
        data = preview.json()
        self.assertEqual(data["counts"]["games"], 2)
        self.assertEqual(data["counts"]["files"], 2)
        self.assertEqual(
            data["counts"]["bytes"],
            len(b"brazil-data") + len(b"japan-data"),
        )
        self.assertTrue(europe_path.exists())
        self.assertTrue(brazil_path.exists())
        self.assertTrue(japan_path.exists())
        deleted_titles = sorted(item["title"] for item in data["items"])
        self.assertEqual(
            deleted_titles,
            [
                "Battletoads (Brazil) (En,Pt-BR) (Conector) (Unl)",
                "Battletoads (Japan) (Columbus Circle)",
            ],
        )
        self.assertTrue(
            all(
                item["keeper"]["title"] == "Battletoads (Europe)"
                for item in data["items"]
            )
        )

        response = self.client.post(
            reverse("games:platform_duplicates", args=[self.platform.pk])
        )

        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.assertTrue(europe_path.exists())
        self.assertFalse(brazil_path.exists())
        self.assertFalse(japan_path.exists())
        self.assertTrue(Game.objects.filter(pk=game.pk).exists())
        self.assertEqual(GameFile.objects.filter(game=game).count(), 1)
        self.assertEqual(
            GameFile.objects.get(game=game).file_name,
            "Battletoads (Europe).zip",
        )

    def test_same_game_revisions_keep_highest_revision(self):
        from apps.library.duplicates import build_duplicate_plan

        game, _rev1, rev1_path = self._owned_game(
            "Bases Loaded (USA) (Rev 1)",
            Game.Region.USA,
            "Bases Loaded (USA) (Rev 1).zip",
            b"rev1",
        )
        _rev2, rev2_path = self._add_file(
            game, "Bases Loaded (USA) (Rev 2).zip", b"rev2"
        )
        _rev3, rev3_path = self._add_file(
            game, "Bases Loaded (USA) (Rev 3).zip", b"rev3"
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(
            plan["items"][0]["keeper"]["title"],
            "Bases Loaded (USA) (Rev 3)",
        )
        deleted = {
            file["relative_path"]
            for item in plan["items"]
            for file in item["files"]
        }
        self.assertEqual(
            deleted,
            {
                "Bases Loaded (USA) (Rev 1).zip",
                "Bases Loaded (USA) (Rev 2).zip",
            },
        )

        response = self.client.post(
            reverse("games:platform_duplicates", args=[self.platform.pk])
        )
        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.assertTrue(rev3_path.exists())
        self.assertFalse(rev1_path.exists())
        self.assertFalse(rev2_path.exists())
        self.assertEqual(GameFile.objects.filter(game=game).count(), 1)

    def test_multidisc_set_is_kept_whole(self):
        from apps.library.duplicates import build_duplicate_plan

        game, _disc1, disc1_path = self._owned_game(
            "Disc Game (USA) (Disc 1)",
            Game.Region.USA,
            "Disc Game (USA) (Disc 1).bin",
            b"disc-one",
        )
        _disc2, disc2_path = self._add_file(
            game, "Disc Game (USA) (Disc 2).bin", b"disc-two"
        )
        _proto, proto_path = self._add_file(
            game, "Disc Game (USA) (Proto 1) (Disc 1).bin", b"proto"
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["files"], 1)
        deleted = {
            file["relative_path"]
            for item in plan["items"]
            for file in item["files"]
        }
        self.assertEqual(
            deleted, {"Disc Game (USA) (Proto 1) (Disc 1).bin"}
        )
        self.assertEqual(plan["items"][0]["keeper"]["title"], "Disc Game (USA) (Disc 1)")

    def test_selected_duplicates_only_are_deleted(self):
        from apps.library.models import IgnoredDuplicate

        game, _europe_file, europe_path = self._owned_game(
            "Battletoads",
            Game.Region.EUROPE,
            "Battletoads (Europe).zip",
            b"europe-data",
        )
        _brazil_file, brazil_path = self._add_file(
            game, "Battletoads (Brazil) (Unl).zip", b"brazil-data"
        )
        _japan_file, japan_path = self._add_file(
            game, "Battletoads (Japan).zip", b"japan-data"
        )
        preview = self.client.get(
            reverse(
                "games:platform_duplicates_preview", args=[self.platform.pk]
            )
        ).json()
        self.assertEqual(len(preview["items"]), 2)
        self.assertTrue(all(item.get("key") for item in preview["items"]))
        brazil_item = next(
            item
            for item in preview["items"]
            if "(Brazil)" in item["title"]
        )

        response = self.client.post(
            reverse("games:platform_duplicates", args=[self.platform.pk]),
            {"selection": "1", "items": [brazil_item["key"]]},
        )

        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.assertTrue(europe_path.exists())
        self.assertFalse(brazil_path.exists())
        self.assertTrue(japan_path.exists())
        self.assertFalse(
            IgnoredDuplicate.objects.filter(platform=self.platform).exists()
        )

    def test_ignored_duplicate_is_skipped_until_unignored(self):
        from apps.core.models import AppSetting
        from apps.library.models import IgnoredDuplicate

        usa, _usa_file, usa_path = self._owned_game(
            "Classic Game (USA)",
            Game.Region.USA,
            "Classic Game (USA).zip",
            b"usa",
        )
        _europe, _europe_file, europe_path = self._owned_game(
            "Classic Game (Europe)",
            Game.Region.EUROPE,
            "Classic Game (Europe).zip",
            b"europe-data",
        )
        plan = self.client.get(
            reverse(
                "games:platform_duplicates_preview", args=[self.platform.pk]
            )
        ).json()
        key = plan["items"][0]["key"]

        response = self.client.post(
            reverse(
                "games:platform_duplicates_ignore", args=[self.platform.pk]
            ),
            {"key": key},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "key": key})
        self.assertTrue(
            IgnoredDuplicate.objects.filter(
                platform=self.platform, key=key
            ).exists()
        )
        self.assertTrue(usa_path.exists())
        self.assertTrue(europe_path.exists())

        preview = self.client.get(
            reverse(
                "games:platform_duplicates_preview", args=[self.platform.pk]
            )
        ).json()
        self.assertEqual(preview["items"], [])
        self.assertEqual(preview["counts"]["files"], 0)

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_regions = ["europe", "usa"]
        settings.save(update_fields=["one_game_one_rom_regions"])
        preview = self.client.get(
            reverse(
                "games:platform_duplicates_preview", args=[self.platform.pk]
            )
        ).json()
        self.assertEqual(preview["items"], [])
        self.assertEqual(
            IgnoredDuplicate.objects.filter(
                platform=self.platform, key=key
            ).count(),
            1,
        )
        self.assertEqual(Game.objects.filter(pk=usa.pk).count(), 1)

    def test_streaming_apply_reports_progress_events(self):
        import json

        game, _europe_file, europe_path = self._owned_game(
            "Battletoads",
            Game.Region.EUROPE,
            "Battletoads (Europe).zip",
            b"europe-data",
        )
        _brazil_file, brazil_path = self._add_file(
            game, "Battletoads (Brazil) (Unl).zip", b"brazil-data"
        )
        _japan_file, japan_path = self._add_file(
            game, "Battletoads (Japan).zip", b"japan-data"
        )

        response = self.client.post(
            reverse("games:platform_duplicates", args=[self.platform.pk]),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"], "application/x-ndjson"
        )
        payload = b"".join(response.streaming_content).decode()
        events = [json.loads(line) for line in payload.splitlines() if line]
        self.assertEqual(events[0]["event"], "start")
        self.assertEqual(events[0]["total_files"], 2)
        progress = [event for event in events if event["event"] == "progress"]
        self.assertEqual([event["done"] for event in progress], [1, 2])
        self.assertTrue(all(event["total"] == 2 for event in progress))
        final = events[-1]
        self.assertEqual(final["event"], "done")
        self.assertEqual(final["deleted_files"], 2)
        self.assertEqual(final["deleted_releases"], 2)
        self.assertEqual(final["failed"], 0)
        self.assertTrue(europe_path.exists())
        self.assertFalse(brazil_path.exists())
        self.assertFalse(japan_path.exists())
        self.assertEqual(GameFile.objects.filter(game=game).count(), 1)

    def test_chd_track_member_does_not_override_release_name(self):
        from apps.library.duplicates import build_duplicate_plan

        vecinos = Game.objects.create(
            title="DreamWorks Vecinos Invasores (Spain)",
            platform=self.platform,
            region=Game.Region.SPAIN,
            status=Game.Status.OWNED,
        )
        shark = Game.objects.create(
            title="DreamWorks Shark Tale (Europe)",
            platform=self.platform,
            region=Game.Region.EUROPE,
            status=Game.Status.OWNED,
        )
        for game, filename in (
            (vecinos, "DreamWorks Vecinos Invasores (Spain).chd"),
            (shark, "DreamWorks Shark Tale (Europe).chd"),
        ):
            path = self.root_path / filename
            path.write_bytes(b"disc")
            GameFile.objects.create(
                root=self.root,
                game=game,
                relative_path=filename,
                file_name=filename,
                extension=".chd",
                size_bytes=len(b"disc"),
                archive_member="Track 1",
            )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 0)
        self.assertEqual(plan["items"], [])

    def test_multidisc_chd_tracks_are_kept_together(self):
        from apps.library.duplicates import build_duplicate_plan

        game, disc1_file, _disc1_path = self._owned_game(
            "Disc Game (USA) (Disc 1)",
            Game.Region.USA,
            "Disc Game (USA) (Disc 1).chd",
            b"disc-one",
        )
        GameFile.objects.filter(pk=disc1_file.pk).update(
            extension=".chd", archive_member="Track 1"
        )
        disc2_file, _disc2_path = self._add_file(
            game,
            "Disc Game (USA) (Disc 2).chd",
            b"disc-two",
        )
        GameFile.objects.filter(pk=disc2_file.pk).update(
            extension=".chd", archive_member="Track 2"
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 0)
        self.assertEqual(plan["items"], [])

    def test_duplicate_copy_of_same_part_is_removed(self):
        from apps.library.duplicates import build_duplicate_plan

        game, _disc1, _path1 = self._owned_game(
            "Disc Game (USA) (Disc 1)",
            Game.Region.USA,
            "Disc Game (USA) (Disc 1).bin",
            b"disc-one",
        )
        _disc2, _path2 = self._add_file(
            game, "Disc Game (USA) (Disc 2).bin", b"disc-two"
        )
        copy_dir = self.root_path / "copy"
        copy_dir.mkdir()
        copy_path = copy_dir / "Disc Game (USA) (Disc 1).bin"
        copy_path.write_bytes(b"disc-one")
        GameFile.objects.create(
            root=self.root,
            game=game,
            relative_path="copy/Disc Game (USA) (Disc 1).bin",
            file_name="Disc Game (USA) (Disc 1).bin",
            size_bytes=len(b"disc-one"),
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["files"], 1)
        self.assertEqual(
            plan["items"][0]["files"][0]["relative_path"],
            "copy/Disc Game (USA) (Disc 1).bin",
        )

        response = self.client.post(
            reverse("games:platform_duplicates", args=[self.platform.pk])
        )
        self.assertRedirects(
            response, reverse("games:platform", args=[self.platform.pk])
        )
        self.assertFalse(copy_path.exists())
        self.assertEqual(
            sorted(
                GameFile.objects.filter(game=game).values_list(
                    "relative_path", flat=True
                )
            ),
            [
                "Disc Game (USA) (Disc 1).bin",
                "Disc Game (USA) (Disc 2).bin",
            ],
        )

    def test_multiside_set_is_kept_whole(self):
        from apps.library.duplicates import build_duplicate_plan

        game, _side_a, _path_a = self._owned_game(
            "Side Game (USA) (Tape 1 of 2 Side A)",
            Game.Region.USA,
            "Side Game (USA) (Tape 1 of 2 Side A).tap",
            b"side-a",
        )
        _side_b, _path_b = self._add_file(
            game,
            "Side Game (USA) (Tape 2 of 2 Side B).tap",
            b"side-b",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 0)
        self.assertEqual(plan["items"], [])

    def test_cloneof_side_options_from_pc_dat_are_kept_together(self):
        from apps.dats.models import DatFile, DatGame
        from apps.library.duplicates import build_duplicate_plan

        dat = DatFile.objects.create(
            platform=self.platform,
            is_primary=True,
            name="P/C Side Test",
            entry_count=2,
        )
        side_a = "Insert Coins 2 - Side A (Spain)"
        side_b = "Insert Coins 2 - Side B (Spain)"
        DatGame.objects.create(
            dat=dat,
            name=side_a,
            rom_name=f"{side_a}.tap",
            region="Spain",
            crc="11111111",
        )
        DatGame.objects.create(
            dat=dat,
            name=side_b,
            rom_name=f"{side_b}.tap",
            region="Spain",
            crc="22222222",
            cloneof=side_a,
        )
        for title, crc in ((side_a, "11111111"), (side_b, "22222222")):
            game = Game.objects.create(
                title=title,
                platform=self.platform,
                region=Game.Region.SPAIN,
                status=Game.Status.OWNED,
            )
            filename = f"{title}.tap"
            path = self.root_path / filename
            path.write_bytes(b"side")
            GameFile.objects.create(
                root=self.root,
                game=game,
                relative_path=filename,
                file_name=filename,
                extension=".tap",
                size_bytes=len(b"side"),
                crc32=crc,
            )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 0)
        self.assertEqual(plan["items"], [])

    def test_arcade_multifile_games_keep_all_roms_and_drop_copies(self):
        from apps.dats.models import DatFile, DatGame
        from apps.library.duplicates import build_duplicate_plan

        dat = DatFile.objects.create(
            platform=self.platform,
            is_primary=True,
            name="Arcade Multi-file",
            entry_count=4,
        )
        for game_name, rom_name, crc in (
            ("Pac-Man", "pm1.bin", "AAAAAAAA"),
            ("Pac-Man", "pm2.bin", "BBBBBBBB"),
            ("Ms. Pac-Man", "pm1.bin", "AAAAAAAA"),
            ("Ms. Pac-Man", "msp.bin", "CCCCCCCC"),
        ):
            DatGame.objects.create(
                dat=dat,
                name=game_name,
                rom_name=rom_name,
                crc=crc,
            )
        pacman = Game.objects.create(
            title="Pac-Man",
            platform=self.platform,
            region=Game.Region.WORLD,
            status=Game.Status.OWNED,
        )
        ms_pacman = Game.objects.create(
            title="Ms. Pac-Man",
            platform=self.platform,
            region=Game.Region.WORLD,
            status=Game.Status.OWNED,
        )
        files = [
            (pacman, "pm1.bin", "AAAAAAAA", b"pm1"),
            (pacman, "pm2.bin", "BBBBBBBB", b"pm2"),
            (ms_pacman, "pm1.bin", "AAAAAAAA", b"pm1-other"),
            (ms_pacman, "msp.bin", "CCCCCCCC", b"msp"),
        ]
        for game, filename, crc, data in files:
            path = self.root_path / f"{game.title} - {filename}"
            path.write_bytes(data)
            GameFile.objects.create(
                root=self.root,
                game=game,
                relative_path=path.name,
                file_name=filename,
                extension=".bin",
                size_bytes=len(data),
                crc32=crc,
            )
        copy_dir = self.root_path / "copy"
        copy_dir.mkdir()
        copy_path = copy_dir / "pm1.bin"
        copy_path.write_bytes(b"pm1")
        GameFile.objects.create(
            root=self.root,
            game=pacman,
            relative_path="copy/pm1.bin",
            file_name="pm1.bin",
            extension=".bin",
            size_bytes=len(b"pm1"),
            crc32="AAAAAAAA",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["files"], 1)
        self.assertEqual(
            plan["items"][0]["files"][0]["relative_path"],
            "copy/pm1.bin",
        )
        self.assertNotIn(
            "Pac-Man",
            {
                item["title"]
                for item in plan["items"]
                if item["files"][0]["relative_path"] != "copy/pm1.bin"
            },
        )
        self.assertEqual(
            {
                (game.title, file_name)
                for game, file_name, _crc, _data in files
            },
            {
                ("Pac-Man", "pm1.bin"),
                ("Pac-Man", "pm2.bin"),
                ("Ms. Pac-Man", "pm1.bin"),
                ("Ms. Pac-Man", "msp.bin"),
            },
        )

    def test_region_priority_beats_revision_in_duplicate_preview(self):
        from apps.core.models import AppSetting
        from apps.library.duplicates import build_duplicate_plan

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_regions = ["spain", "europe", "usa"]
        settings.save(update_fields=["one_game_one_rom_regions"])
        spain, _spain_file, spain_path = self._owned_game(
            "Regional Game (Spain) (Rev 1)",
            Game.Region.SPAIN,
            "Regional Game (Spain) (Rev 1).zip",
            b"spain",
        )
        _usa, _usa_file, usa_path = self._owned_game(
            "Regional Game (USA)",
            Game.Region.USA,
            "Regional Game (USA).zip",
            b"usa",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["items"][0]["keeper"]["title"], spain.title)
        self.assertEqual(
            plan["items"][0]["files"][0]["relative_path"], usa_path.name
        )
        self.assertTrue(spain_path.exists())

    def test_cloneof_links_localized_releases_without_guessing(self):
        from apps.dats.models import DatFile, DatGame
        from apps.library.duplicates import build_duplicate_plan

        dat = DatFile.objects.create(
            platform=self.platform,
            is_primary=True,
            name="Clone Test",
            entry_count=3,
        )
        parent_title = "Over the Hedge (USA)"
        child_title = "Vecinos Invasores (Spain)"
        other_title = "Shark Tale (Europe)"
        DatGame.objects.create(
            dat=dat,
            name=parent_title,
            rom_name=f"{parent_title}.chd",
            region="USA",
            crc="AAAAAAAA",
        )
        DatGame.objects.create(
            dat=dat,
            name=child_title,
            rom_name=f"{child_title}.chd",
            region="Spain",
            crc="BBBBBBBB",
            cloneof=parent_title,
        )
        DatGame.objects.create(
            dat=dat,
            name=other_title,
            rom_name=f"{other_title}.chd",
            region="Europe",
            crc="CCCCCCCC",
        )
        files = []
        for title, region, crc in (
            (parent_title, Game.Region.USA, "aaaaaaaa"),
            (child_title, Game.Region.SPAIN, "bbbbbbbb"),
            (other_title, Game.Region.EUROPE, "cccccccc"),
        ):
            game = Game.objects.create(
                title=title,
                platform=self.platform,
                region=region,
                status=Game.Status.OWNED,
            )
            filename = f"{title}.chd"
            path = self.root_path / filename
            path.write_bytes(b"disc")
            files.append(
                GameFile.objects.create(
                    root=self.root,
                    game=game,
                    relative_path=filename,
                    file_name=filename,
                    extension=".chd",
                    size_bytes=len(b"disc"),
                    crc32=crc,
                    archive_member="Track 1",
                )
            )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 1)
        self.assertEqual(plan["counts"]["files"], 1)
        item = plan["items"][0]
        self.assertEqual(item["keeper"]["title"], parent_title)
        self.assertEqual(item["title"], child_title)
        self.assertEqual(item["files"][0]["id"], files[1].pk)
        self.assertNotIn(
            other_title,
            {item["title"], item["keeper"]["title"]},
        )

class MatchingResolverParityTests(TestCase):
    def test_game_index_and_targeted_matcher_share_precedence(self):
        from apps.games.models import Game
        from apps.library.matching import (
            TargetedGameMatcher,
            build_game_index,
        )
        from apps.platforms.models import Platform

        platform = Platform.objects.create(name="Parity Platform")
        Game.objects.create(
            title="Parity Game (USA)",
            platform=platform,
            region=Game.Region.USA,
            variant_group="Parity Game",
        )
        index = build_game_index(platform)
        matcher = TargetedGameMatcher(platform)

        cases = [
            ("Parity Game (USA)", "Parity Game"),
            ("Parity Game (Europe)", "Parity Game"),
            ("Parity Game (USA) (Rev 1)", "Parity Game"),
            ("Unrelated Game", ""),
        ]
        for name, variant_group in cases:
            from_index = index.match_dat_entry(name, variant_group)
            from_sql = matcher.match_dat_entry(name, variant_group)
            self.assertEqual(
                from_index.pk if from_index is not None else None,
                from_sql.pk if from_sql is not None else None,
                name,
            )
        self.assertEqual(
            index.match_loose_title("Parity Game (USA)").pk,
            matcher.match_loose_title("Parity Game (USA)").pk,
        )

class GoldenIdentityContractTests(TestCase):
    def setUp(self):
        import tempfile as _tempfile

        self.tmp = _tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        override.enable()
        self.addCleanup(override.disable)

    def test_golden_titles_and_part_markers(self):
        from apps.games.titles import (
            clean_title,
            normalize_clone_title,
            normalize_loose_title,
            normalize_release_title,
            normalize_variant_title,
            release_part_marker,
        )

        self.assertEqual(
            normalize_loose_title("Pokémon! (Europe) [Rev 1]"),
            "pokemon",
        )
        self.assertEqual(
            normalize_release_title("Pokémon: Edición Especial! (Spain)"),
            "pokemon edicion especial",
        )
        self.assertEqual(
            normalize_release_title("Insert Coins 2 - Side A (128K) (Spain)"),
            "insert coins 2",
        )
        self.assertEqual(
            normalize_release_title(
                "Insert Coins 2 (128K) (Spain) (Side A)"
            ),
            "insert coins 2",
        )
        self.assertNotEqual(
            normalize_clone_title("Game (Side A)"),
            normalize_clone_title("Game (Side B)"),
        )
        self.assertNotEqual(
            normalize_release_title("Ms. Pac-Man (Namco)"),
            normalize_release_title("Ms. Pac-Man (Tengen)"),
        )
        self.assertNotEqual(
            normalize_release_title("Game (USA) (Retro-Bit Generations)"),
            normalize_release_title("Game (USA)"),
        )
        self.assertEqual(
            normalize_variant_title("Pokémon! (USA) (Rev 2)"),
            normalize_variant_title("Pokemon! (Europe)"),
        )
        self.assertEqual(
            clean_title("Pokémon: Edición Especial! (Spain) (Rev 1)"),
            "Pokémon: Edición Especial!",
        )
        self.assertEqual(release_part_marker("Game - Side A"), "sidea")
        self.assertEqual(
            release_part_marker("Game (Tape 1 of 2 Side B)"),
            "tape1of2sideb",
        )
        self.assertEqual(
            release_part_marker("Insert Coins 2 - Side B (128K)"),
            "sideb",
        )

    def test_dat_and_catalogue_resolvers_agree_for_golden_entries(self):
        from apps.dats.index import DatIndex
        from apps.dats.models import DatFile, DatGame
        from apps.games.models import Game
        from apps.library.matching import (
            TargetedGameMatcher,
            build_game_index,
        )
        from apps.platforms.models import Platform

        platform = Platform.objects.create(
            name="Golden Resolver Platform",
            extensions=".tap,.iso",
            folder_name="golden-resolver",
        )
        dat = DatFile.objects.create(
            platform=platform, name="Golden DAT", is_primary=True
        )
        entries = [
            ("Pokémon Party (Spain) (Tape 1 of 2 Side A)", "AAAA0001", ""),
            ("Pokémon Party (Spain) (Tape 1 of 2 Side B)", "AAAA0002", ""),
            ("Over the Hedge (USA)", "BBBB0001", ""),
            (
                "Vecinos Invasores (Spain)",
                "BBBB0002",
                "Over the Hedge (USA)",
            ),
            ("Disc Game (USA) (Disc 1)", "CCCC0001", ""),
            ("Disc Game (USA) (Disc 2)", "CCCC0002", ""),
        ]
        for name, crc, cloneof in entries:
            DatGame.objects.create(
                dat=dat,
                name=name,
                rom_name=f"{name}.tap",
                crc=crc,
                cloneof=cloneof,
            )
        index = DatIndex.for_platform(platform)
        parent = index.match_payload("Over the Hedge (USA)")
        child = index.match_payload("Vecinos Invasores (Spain)", "BBBB0002")
        self.assertTrue(parent.variant_group)
        self.assertEqual(child.variant_group, parent.variant_group)
        resolved = {}
        for row in DatGame.objects.filter(dat=dat).order_by("pk"):
            entry = index.match_payload(Path(row.rom_name).stem, row.crc)
            resolved[entry.name] = entry
        games = {
            name: Game.objects.create(
                title=name,
                platform=platform,
                variant_group=entry.variant_group,
                status=Game.Status.OWNED,
            )
            for name, entry in resolved.items()
        }
        game_index = build_game_index(platform)
        targeted = TargetedGameMatcher(platform)

        for name, entry in resolved.items():
            payload_stem = Path(entry.rom_name).stem
            matched = index.match_payload(payload_stem)
            self.assertEqual(matched.name, name)
            self.assertEqual(
                index.match_payload("renamed-download", entry.crc).name,
                name,
            )
            expected = games[name]
            self.assertEqual(
                game_index.match_dat_entry(
                    entry.name, entry.variant_group
                ).pk,
                expected.pk,
            )
            self.assertEqual(
                targeted.match_dat_entry(
                    entry.name, entry.variant_group
                ).pk,
                expected.pk,
            )

    def test_side_b_folder_import_and_missing_parts_share_contract(self):
        import zlib

        from apps.core.models import AppSetting
        from apps.dats.models import DatFile, DatGame
        from apps.games.models import Game
        from apps.library.folder_import import import_folder
        from apps.library.models import GameFile, RootFolder
        from apps.library.parts import (
            expected_part_markers,
            missing_part_markers,
        )
        from apps.library.services import platform_library_path
        from apps.platforms.models import Platform

        app_settings = AppSetting.get_solo()
        app_settings.one_game_one_rom_enabled = False
        app_settings.save(update_fields=["one_game_one_rom_enabled"])
        platform = Platform.objects.create(
            name="Golden Tap Platform",
            extensions=".tap",
            folder_name="golden-tap",
            import_format="zip",
            compression_level=1,
        )
        dat = DatFile.objects.create(
            platform=platform, name="Golden Tap DAT", is_primary=True
        )
        side_a_name = "Pokémon Party (Spain) (Tape 1 of 2 Side A)"
        side_b_name = "Pokémon Party (Spain) (Tape 1 of 2 Side B)"
        side_a_payload = b"pokemon-side-a"
        side_b_payload = b"pokemon-side-b"
        DatGame.objects.create(
            dat=dat,
            name=side_a_name,
            rom_name=f"{side_a_name}.tap",
            crc=f"{zlib.crc32(side_a_payload) & 0xFFFFFFFF:08X}",
            region="Spain",
        )
        DatGame.objects.create(
            dat=dat,
            name=side_b_name,
            rom_name=f"{side_b_name}.tap",
            crc=f"{zlib.crc32(side_b_payload) & 0xFFFFFFFF:08X}",
            region="Spain",
        )
        game = Game.objects.create(
            title=side_a_name,
            platform=platform,
            region=Game.Region.SPAIN,
            status=Game.Status.OWNED,
        )
        root_path = platform_library_path(platform)
        root_path.mkdir(parents=True, exist_ok=True)
        root = RootFolder.objects.create(path=str(root_path), platform=platform)
        existing = root_path / f"{side_a_name}.zip"
        existing.write_bytes(b"placeholder")
        GameFile.objects.create(
            root=root,
            game=game,
            relative_path=existing.name,
            file_name=f"{side_a_name}.tap",
            extension=".zip",
            archive_member=f"{side_a_name}.tap",
            crc32=f"{zlib.crc32(side_a_payload) & 0xFFFFFFFF:08X}",
        )
        self.assertEqual(
            expected_part_markers(game),
            {"tape1of2sidea", "tape1of2sideb"},
        )
        self.assertEqual(
            missing_part_markers(game), {"tape1of2sideb"}
        )
        incoming = self.base / "incoming"
        incoming.mkdir()
        (incoming / f"{side_b_name}.tap").write_bytes(side_b_payload)

        result = import_folder(incoming)

        self.assertEqual(result["imported"], 1, result)
        self.assertEqual(result["duplicates"], 0, result)
        self.assertEqual(game.files.count(), 2)
        self.assertEqual(missing_part_markers(game), set())
