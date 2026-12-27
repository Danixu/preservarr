import hashlib
import shutil
import subprocess
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import AppSetting, IntegrityIssue, IntegrityScan
from apps.dats.models import DatFile, DatGame
from apps.dats.sync import import_dat_file
from apps.games.models import Game
from apps.library.duplicates import apply_duplicate_plan, build_duplicate_plan
from apps.library.integrity import run_integrity_scan
from apps.library.models import GameFile, GameFileMember, RootFolder
from apps.library.services import scan_root
from apps.platforms.models import Platform


class ArcadeDuplicateTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )

    def _game(self, short_name, title):
        return Game.objects.create(
            title=title,
            short_name=short_name,
            platform=self.platform,
            status=Game.Status.OWNED,
        )

    def _file(self, game, relative_path, file_name, data, crc):
        path = self.root_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return GameFile.objects.create(
            root=self.root,
            game=game,
            relative_path=relative_path,
            file_name=file_name,
            extension=Path(file_name).suffix.lower(),
            size_bytes=len(data),
            crc32=crc,
        )

    def test_clone_like_games_with_identical_content_are_never_duplicates(self):
        pacman = self._game("pacman", "Pac-Man (Midway)")
        puckman = self._game("puckman", "PuckMan (Japan set 1)")
        self._file(pacman, "pacman.zip", "pacman.zip", b"same", "AAAAAAAA")
        self._file(puckman, "puckman.zip", "puckman.zip", b"same", "AAAAAAAA")

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"], {"games": 0, "files": 0, "bytes": 0})
        self.assertEqual(plan["items"], [])

    def test_exact_copy_of_same_set_is_removed_and_keeper_stays(self):
        pacman = self._game("pacman", "Pac-Man (Midway)")
        keeper = self._file(
            pacman, "pacman.zip", "pacman.zip", b"pacman-data", "AAAAAAAA"
        )
        duplicate = self._file(
            pacman,
            "backup/pacman.zip",
            "pacman.zip",
            b"pacman-data",
            "AAAAAAAA",
        )
        other_game = self._game("puckman", "PuckMan (Japan set 1)")
        self._file(
            other_game, "puckman.zip", "puckman.zip", b"pacman-data", "AAAAAAAA"
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 1)
        self.assertEqual(plan["counts"]["files"], 1)
        self.assertEqual(plan["counts"]["bytes"], len(b"pacman-data"))
        item = plan["items"][0]
        self.assertEqual(item["title"], "Pac-Man (Midway)")
        self.assertEqual(item["files"][0]["id"], duplicate.pk)
        self.assertEqual(
            item["files"][0]["relative_path"], "backup/pacman.zip"
        )
        self.assertEqual(item["keeper"]["id"], keeper.pk)

        result = apply_duplicate_plan(self.platform)

        self.assertEqual(result["deleted_files"], 1)
        self.assertFalse((self.root_path / "backup/pacman.zip").exists())
        self.assertTrue((self.root_path / "pacman.zip").exists())
        self.assertTrue((self.root_path / "puckman.zip").exists())
        self.assertTrue(Game.objects.filter(pk=pacman.pk).exists())
        self.assertTrue(Game.objects.filter(pk=other_game.pk).exists())
        self.assertTrue(GameFile.objects.filter(pk=keeper.pk).exists())
        self.assertFalse(GameFile.objects.filter(pk=duplicate.pk).exists())

    def test_same_set_with_different_content_is_not_a_duplicate(self):
        galaga = self._game("galaga", "Galaga (Namco rev. B)")
        self._file(galaga, "galaga.zip", "galaga.zip", b"old-version", "11111111")
        self._file(
            galaga,
            "new/galaga.zip",
            "galaga.zip",
            b"new-version",
            "22222222",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"], {"games": 0, "files": 0, "bytes": 0})
        self.assertEqual(plan["items"], [])

    def test_duplicate_preview_endpoint_supports_arcade(self):
        pacman = self._game("pacman", "Pac-Man (Midway)")
        self._file(pacman, "pacman.zip", "pacman.zip", b"x", "AAAAAAAA")
        self._file(
            pacman, "copy/pacman.zip", "pacman.zip", b"x", "AAAAAAAA"
        )
        from django.contrib.auth import get_user_model
        from django.test import Client

        user = get_user_model().objects.create_user(
            username="arcade-dup", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse(
                "games:platform_duplicates_preview",
                args=[self.platform.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["counts"]["games"], 1)
        self.assertEqual(data["counts"]["files"], 1)


class ArcadeVerificationTests(TestCase):
    ROMS = {
        "pacman.6e": b"pacman-main-program",
        "bios.bin": b"neogeo-bios-data",
        "z80.bin": b"z80-cpu-device",
        "bad.bin": b"bad-dump-content",
        "optional.bin": b"optional-content",
        "201-s1.bin": b"missing-nodump-data",
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
            PRESERVARR_INTEGRITY_QUARANTINE_DIR=(
                str(Path(self.tmp.name) / "quarantine")
            ),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.mame_dat_source = "manual"
        self.platform.set_layout = "non-merged"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "mame_dat_source",
                "set_layout",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()
        xml_path = Path(self.tmp.name) / "mame-0289.xml"
        xml_path.write_text(self._listxml(), encoding="utf-8")
        import_dat_file(
            self.platform, xml_path, source=DatFile.Source.MAME
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self.pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )

    def _rom(self, name, data, *, extra=""):
        crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"
        sha1 = hashlib.sha1(data).hexdigest().upper()
        return (
            f'<rom name="{name}" size="{len(data)}" crc="{crc}" '
            f'sha1="{sha1}" {extra}/>'
        )

    def _listxml(self) -> str:
        r = self.ROMS
        return f"""<?xml version="1.0"?>
<mame build="0.289">
  <machine name="neogeo" isbios="yes" runnable="no">
    <description>Neo-Geo</description>
    {self._rom("bios.bin", r["bios.bin"])}
  </machine>
  <machine name="z80" isdevice="yes" runnable="no">
    <description>Zilog Z80</description>
    {self._rom("z80.bin", r["z80.bin"])}
  </machine>
  <machine name="pacman" romof="neogeo" runnable="yes">
    <description>Pac-Man (Midway)</description>
    <year>1980</year>
    <manufacturer>Namco (Midway license)</manufacturer>
    <device_ref name="z80"/>
    {self._rom("pacman.6e", r["pacman.6e"])}
    {self._rom("bios.bin", r["bios.bin"], extra='merge="bios.bin"')}
    {self._rom("bad.bin", r["bad.bin"], extra='status="baddump"')}
    {self._rom("optional.bin", r["optional.bin"], extra='optional="yes"')}
    {self._rom("201-s1.bin", r["201-s1.bin"], extra='status="nodump"')}
  </machine>
</mame>
"""

    def _write_zip(self, name, entries):
        path = self.root_path / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for member, data in entries.items():
                archive.writestr(member, data)
        return path

    def _required(self):
        return {
            "pacman.6e": self.ROMS["pacman.6e"],
            "bios.bin": self.ROMS["bios.bin"],
            "z80.bin": self.ROMS["z80.bin"],
            "bad.bin": self.ROMS["bad.bin"],
        }

    def _scan(self):
        return scan_root(self.root, fetch_covers=False)

    def _members(self, game_file):
        return {member.name: member for member in game_file.members.all()}

    def test_complete_zip_checks_every_member_and_persists_states(self):
        self._write_zip("pacman.zip", self._required())

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.game_id, self.pacman.pk)
        self.assertIn("MAME 0.289", game_file.validation_note)
        self.assertIn("non-merged", game_file.validation_note)
        members = self._members(game_file)
        self.assertEqual(
            members["pacman.6e"].status, GameFileMember.Status.VALID
        )
        self.assertEqual(
            members["pacman.6e"].actual_sha1,
            hashlib.sha1(self.ROMS["pacman.6e"]).hexdigest().upper(),
        )
        self.assertEqual(
            members["pacman.6e"].expected_sha1,
            hashlib.sha1(self.ROMS["pacman.6e"]).hexdigest().upper(),
        )
        self.assertEqual(
            members["bad.bin"].status, GameFileMember.Status.VALID
        )
        self.assertEqual(members["bad.bin"].expected_state, "baddump")
        self.assertEqual(
            members["optional.bin"].status,
            GameFileMember.Status.OPTIONAL_MISSING,
        )
        self.assertEqual(
            members["201-s1.bin"].status,
            GameFileMember.Status.NODUMP,
        )
        self.assertEqual(game_file.member_counts["valid"], 4)
        self.assertEqual(game_file.member_counts["issues"], 0)
        self.assertEqual(self.pacman.verification_status, "valid")

    def test_missing_required_member_is_invalid(self):
        entries = self._required()
        entries.pop("z80.bin")
        self._write_zip("pacman.zip", entries)

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertIn("1 missing", game_file.validation_note)
        self.assertIn("z80.bin", game_file.validation_note)
        self.assertIn("another MAME version", game_file.validation_note)
        self.assertEqual(
            self._members(game_file)["z80.bin"].status,
            GameFileMember.Status.MISSING,
        )
        self.assertEqual(game_file.member_counts["missing"], 1)
        self.assertEqual(self.pacman.verification_status, "invalid")

    def test_extra_member_is_invalid(self):
        entries = self._required()
        entries["extra.bin"] = b"not-in-the-set"
        self._write_zip("pacman.zip", entries)

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertIn("1 extra", game_file.validation_note)
        self.assertEqual(
            self._members(game_file)["extra.bin"].status,
            GameFileMember.Status.EXTRA,
        )
        self.assertEqual(game_file.member_counts["extra"], 1)

    def test_crc_mismatch_is_invalid(self):
        entries = self._required()
        entries["bad.bin"] = b"BAD-DUMP-CONTENT"
        self._write_zip("pacman.zip", entries)

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertIn("1 mismatched", game_file.validation_note)
        member = self._members(game_file)["bad.bin"]
        self.assertEqual(member.status, GameFileMember.Status.HASH_MISMATCH)
        self.assertIn("CRC32", member.detail)

    def test_sha1_mismatch_is_detected_even_when_crc_matches(self):
        DatGame.objects.filter(
            dat__platform=self.platform,
            name="pacman",
            rom_name="pacman.6e",
        ).update(sha1="0" * 40)
        self._write_zip("pacman.zip", self._required())

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        member = self._members(game_file)["pacman.6e"]
        self.assertEqual(member.status, GameFileMember.Status.HASH_MISMATCH)
        self.assertIn("SHA1", member.detail)

    def test_size_mismatch_is_invalid(self):
        entries = self._required()
        entries["pacman.6e"] = b"short"
        self._write_zip("pacman.zip", entries)

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        member = self._members(game_file)["pacman.6e"]
        self.assertEqual(member.status, GameFileMember.Status.SIZE_MISMATCH)
        self.assertIn("Expected", member.detail)

    def test_unknown_zip_name_reports_incompatible_version(self):
        self._write_zip("pacman-new.zip", self._required())

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman-new.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertIn("Unknown MAME machine", game_file.validation_note)
        self.assertIn("MAME 0.289", game_file.validation_note)
        self.assertIn("another MAME version", game_file.validation_note)
        self.assertIsNone(game_file.game_id)
        members = self._members(game_file)
        self.assertTrue(members)
        self.assertTrue(
            all(
                member.status == GameFileMember.Status.UNKNOWN
                for member in members.values()
            )
        )
        self.assertEqual(game_file.member_counts["unknown"], len(members))

    def test_split_layout_omits_merged_and_device_roms(self):
        self.platform.set_layout = "split"
        self.platform.save(update_fields=["set_layout"])
        self._write_zip(
            "pacman.zip",
            {
                "pacman.6e": self.ROMS["pacman.6e"],
                "bad.bin": self.ROMS["bad.bin"],
            },
        )

        self._scan()

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        members = self._members(game_file)
        self.assertNotIn("bios.bin", members)
        self.assertNotIn("z80.bin", members)
        self.assertEqual(
            members["optional.bin"].status,
            GameFileMember.Status.OPTIONAL_MISSING,
        )

    def test_integrity_scan_reports_missing_arcade_members(self):
        entries = self._required()
        entries.pop("z80.bin")
        self._write_zip("pacman.zip", entries)
        self._scan()
        game_file = GameFile.objects.get(relative_path="pacman.zip")

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        game_file.refresh_from_db()
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertEqual(
            game_file.members.get(name="z80.bin").status,
            GameFileMember.Status.MISSING,
        )
        corrupt = scan.issues.get(kind=IntegrityIssue.Kind.CORRUPT)
        self.assertTrue(corrupt.metadata["arcade"])
        self.assertTrue(corrupt.metadata["missing"])
        missing = scan.issues.get(kind=IntegrityIssue.Kind.MISSING)
        self.assertEqual(
            missing.metadata["missing"][0]["name"], "z80.bin"
        )
        self.assertFalse(
            scan.issues.filter(kind=IntegrityIssue.Kind.MISNAMED).exists()
        )

    def test_integrity_scan_accepts_complete_arcade_set(self):
        self._write_zip("pacman.zip", self._required())
        self._scan()

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        self.assertEqual(scan.status, IntegrityScan.Status.COMPLETED)
        self.assertEqual(scan.issues.count(), 0)

    def test_game_detail_shows_member_completeness(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        entries = self._required()
        entries.pop("z80.bin")
        self._write_zip("pacman.zip", entries)
        self._scan()
        user = get_user_model().objects.create_user(
            username="arcade-verify", password="secret"
        )
        client = Client()
        client.force_login(user)

        response = client.get(
            reverse("games:detail", args=[self.pacman.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Set integrity")
        self.assertContains(response, "Incomplete set")
        self.assertContains(response, "Required members")
        self.assertContains(response, "MAME 0.289")
        self.assertContains(response, "z80.bin")
        self.assertContains(response, "Missing members")
        self.assertContains(response, "Missing")
        self.assertContains(response, "MAME set does not match")
        self.assertContains(response, "1 missing")

    def test_arcade_detail_labels_are_translated_in_spanish(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        entries = self._required()
        entries.pop("z80.bin")
        self._write_zip("pacman.zip", entries)
        self._scan()
        user = get_user_model().objects.create_user(
            username="arcade-spanish", password="secret"
        )
        client = Client()
        client.force_login(user)
        session = client.session
        session["preservarr_language"] = "es"
        session.save()

        response = client.get(
            reverse("games:detail", args=[self.pacman.pk])
        )

        self.assertContains(response, "Set incompleto")
        self.assertContains(response, "Miembros faltantes")
        self.assertContains(response, "Nombre corto")
        self.assertContains(response, "Dependencias")

    def test_integrity_page_shows_arcade_issue_metadata(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        entries = self._required()
        entries["extra.bin"] = b"not-in-the-set"
        entries.pop("z80.bin")
        self._write_zip("pacman.zip", entries)
        self._scan()
        run_integrity_scan(IntegrityScan.objects.create().pk)
        user = get_user_model().objects.create_user(
            username="arcade-integrity",
            password="secret",
            is_staff=True,
        )
        client = Client()
        client.force_login(user)

        response = client.get(reverse("core:integrity"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "MAME 0.289")
        self.assertContains(response, "Missing")
        self.assertContains(response, "z80.bin")
        self.assertContains(response, "Extra")
        self.assertContains(response, "extra.bin")

    def test_game_detail_shows_complete_set_and_extra_members(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        self._write_zip("pacman.zip", self._required())
        self._scan()
        user = get_user_model().objects.create_user(
            username="arcade-complete", password="secret"
        )
        client = Client()
        client.force_login(user)

        response = client.get(
            reverse("games:detail", args=[self.pacman.pk])
        )
        self.assertContains(response, "Complete set")
        self.assertContains(response, "Required members")
        self.assertNotContains(response, "Missing members")

        entries = self._required()
        entries["extra.bin"] = b"extra-data"
        self._write_zip("pacman.zip", entries)
        self._scan()
        response = client.get(
            reverse("games:detail", args=[self.pacman.pk])
        )
        self.assertContains(response, "Incomplete set")
        self.assertContains(response, "Extra members")
        self.assertContains(response, "extra.bin")


class ArcadeArchiveMergeTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.payload = self.root / "payload.bin"
        self.payload.write_bytes(b"new member data")

    def _archive(self, name, entries, *, level=9):
        path = self.root / name
        with zipfile.ZipFile(
            path, "w", zipfile.ZIP_DEFLATED, compresslevel=level
        ) as archive:
            for member, data in entries.items():
                archive.writestr(member, data)
        return path

    def _local_record(self, path, member):
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(member)
            with path.open("rb") as handle:
                handle.seek(info.header_offset)
                return handle.read(
                    30
                    + len(info.filename.encode())
                    + len(info.extra)
                    + info.compress_size
                )

    def test_adding_member_appends_a_copy_without_recompressing(self):
        from apps.library.importing import _arcade_merge_member

        data = (
            (b"the quick brown fox jumps over the lazy dog " * 100)
            + bytes(range(256)) * 4
        ) * 3
        target = self._archive("set.zip", {"old.bin": data}, level=9)
        before = self._local_record(target, "old.bin")

        self.assertFalse(AppSetting.get_solo().recompress_zip_on_add)
        with patch(
            "apps.library.importing.shutil.copy2", wraps=shutil.copy2
        ) as copy:
            changed = _arcade_merge_member(
                target, "new.bin", self.payload, 1
            )

        self.assertTrue(changed)
        copy.assert_called_once()
        self.assertEqual(
            self._local_record(target, "old.bin"),
            before,
        )
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["old.bin", "new.bin"])
            self.assertEqual(archive.read("old.bin"), data)
            self.assertEqual(archive.read("new.bin"), self.payload.read_bytes())

    def test_batch_additions_copy_existing_archive_once(self):
        from apps.library.importing import _arcade_merge_members

        target = self._archive(
            "set.zip", {"old.bin": b"old data"}, level=9
        )
        before = self._local_record(target, "old.bin")
        second = self.root / "second.bin"
        second.write_bytes(b"second member")

        with patch(
            "apps.library.importing.shutil.copy2", wraps=shutil.copy2
        ) as copy:
            written = _arcade_merge_members(
                target,
                [
                    ("new.bin", self.payload, None),
                    ("second.bin", second, None),
                ],
                1,
            )

        self.assertEqual(written, {"new.bin", "second.bin"})
        copy.assert_called_once()
        self.assertEqual(self._local_record(target, "old.bin"), before)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.namelist(), ["old.bin", "new.bin", "second.bin"]
            )

    def test_batch_additions_to_new_archive_do_not_copy_or_rewrite(self):
        from apps.library.importing import _arcade_merge_members

        target = self.root / "new.zip"
        second = self.root / "second.bin"
        second.write_bytes(b"second member")

        with patch("apps.library.importing.shutil.copy2") as copy:
            written = _arcade_merge_members(
                target,
                [
                    ("new.bin", self.payload, None),
                    ("second.bin", second, None),
                ],
                1,
            )

        self.assertEqual(written, {"new.bin", "second.bin"})
        copy.assert_not_called()
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["new.bin", "second.bin"])
        self.assertFalse(target.with_name("new.zip.part").exists())

    def test_overwriting_member_keeps_full_rewrite(self):
        from apps.dats.index import DatEntry
        from apps.library.importing import _arcade_merge_member

        target = self._archive(
            "set.zip", {"old.bin": b"old data"}, level=9
        )
        original_record = self._local_record(target, "old.bin")
        expected = DatEntry(
            "set", "old.bin", "", crc="DEADBEEF", size=1
        )

        with patch(
            "apps.library.importing.shutil.copy2", wraps=shutil.copy2
        ) as copy:
            changed = _arcade_merge_member(
                target, "old.bin", self.payload, 1, expected=expected
            )

        self.assertTrue(changed)
        copy.assert_not_called()
        self.assertNotEqual(
            self._local_record(target, "old.bin"), original_record
        )
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["old.bin"])
            self.assertEqual(archive.read("old.bin"), self.payload.read_bytes())

    def test_recompress_setting_keeps_full_rewrite_when_adding(self):
        from apps.library.importing import _arcade_merge_member

        data = (
            (b"the quick brown fox jumps over the lazy dog " * 100)
            + bytes(range(256)) * 4
        ) * 3
        target = self._archive("set.zip", {"old.bin": data}, level=9)
        original_record = self._local_record(target, "old.bin")
        settings_obj = AppSetting.get_solo()
        settings_obj.recompress_zip_on_add = True
        settings_obj.save()

        with patch(
            "apps.library.importing.shutil.copy2", wraps=shutil.copy2
        ) as copy:
            changed = _arcade_merge_member(
                target, "new.bin", self.payload, 1
            )

        self.assertTrue(changed)
        copy.assert_not_called()
        self.assertNotEqual(
            self._local_record(target, "old.bin"), original_record
        )
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["old.bin", "new.bin"])


class ArcadeImportSearchTests(TestCase):
    ROMS = {
        "pacman.6e": b"pacman-main-program",
        "bios.bin": b"neogeo-bios-data",
        "z80.bin": b"z80-cpu-device",
        "bad.bin": b"bad-dump-content",
        "optional.bin": b"optional-content",
        "201-s1.bin": b"missing-nodump-data",
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        self.incoming = Path(self.tmp.name) / "incoming"
        self.incoming.mkdir()
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
            PRESERVARR_INTEGRITY_QUARANTINE_DIR=(
                str(Path(self.tmp.name) / "quarantine")
            ),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.mame_dat_source = "manual"
        self.platform.set_layout = "non-merged"
        self.platform.compression_level = 1
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "mame_dat_source",
                "set_layout",
                "compression_level",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()
        xml_path = Path(self.tmp.name) / "mame-0289.xml"
        xml_path.write_text(self._listxml(), encoding="utf-8")
        import_dat_file(
            self.platform, xml_path, source=DatFile.Source.MAME
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self.pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )

    def _rom(self, name, data, *, extra=""):
        crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"
        sha1 = hashlib.sha1(data).hexdigest().upper()
        return (
            f'<rom name="{name}" size="{len(data)}" crc="{crc}" '
            f'sha1="{sha1}" {extra}/>'
        )

    def _listxml(self) -> str:
        r = self.ROMS
        return f"""<?xml version="1.0"?>
<mame build="0.289">
  <machine name="neogeo" isbios="yes" runnable="no">
    <description>Neo-Geo</description>
    {self._rom("bios.bin", r["bios.bin"])}
  </machine>
  <machine name="z80" isdevice="yes" runnable="no">
    <description>Zilog Z80</description>
    {self._rom("z80.bin", r["z80.bin"])}
  </machine>
  <machine name="pacman" romof="neogeo" runnable="yes">
    <description>Pac-Man (Midway)</description>
    <year>1980</year>
    <manufacturer>Namco (Midway license)</manufacturer>
    <device_ref name="z80"/>
    {self._rom("pacman.6e", r["pacman.6e"])}
    {self._rom("bios.bin", r["bios.bin"], extra='merge="bios.bin"')}
    {self._rom("bad.bin", r["bad.bin"], extra='status="baddump"')}
    {self._rom("optional.bin", r["optional.bin"], extra='optional="yes"')}
    {self._rom("201-s1.bin", r["201-s1.bin"], extra='status="nodump"')}
  </machine>
</mame>
"""

    def _required(self):
        return {
            "pacman.6e": self.ROMS["pacman.6e"],
            "bios.bin": self.ROMS["bios.bin"],
            "z80.bin": self.ROMS["z80.bin"],
            "bad.bin": self.ROMS["bad.bin"],
        }

    def _write_zip(self, path, entries):
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for member, data in entries.items():
                archive.writestr(member, data)
        return path

    def _write_rom(self, name, data):
        path = self.incoming / name
        path.write_bytes(data)
        return path

    def _import(self, source, **kwargs):
        from apps.library.importing import import_source

        return import_source(source, self.pacman, **kwargs)

    def test_complete_zip_is_installed_as_short_name_without_changing_members(
        self,
    ):
        source = self._write_zip(
            self.incoming / "Pac-Man (download).zip", self._required()
        )

        result = self._import(source)

        target = self.root_path / "pacman.zip"
        self.assertEqual(result.written, [target])
        self.assertFalse(result.errors)
        self.assertTrue(source.exists())
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), set(self._required()))
            for member, data in self._required().items():
                self.assertEqual(archive.read(member), data)
        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.game_id, self.pacman.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(
            set(
                game_file.members.filter(
                    status=GameFileMember.Status.VALID
                ).values_list("name", flat=True)
            ),
            set(self._required()),
        )

        duplicate = self._import(source)
        self.assertEqual(duplicate.written, [])
        self.assertEqual(duplicate.skipped, [target])

    def test_loose_roms_accumulate_until_the_set_is_complete(self):
        from apps.library.parts import game_is_incomplete

        first = self._write_rom("pacman.6e", self.ROMS["pacman.6e"])
        result = self._import(first)

        target = self.root_path / "pacman.zip"
        self.assertEqual(result.written, [target])
        self.assertEqual(GameFile.objects.count(), 1)
        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertIn("3 missing", game_file.validation_note)
        self.assertEqual(
            game_file.members.get(name="pacman.6e").status,
            GameFileMember.Status.VALID,
        )
        self.assertTrue(game_is_incomplete(self.pacman))
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["pacman.6e"])
        self.assertFalse((self.root_path / "pacman.6e.zip").exists())

        repeated = self._import(first)
        self.assertEqual(repeated.written, [])
        self.assertEqual(repeated.skipped, [target])

        for name in ("bios.bin", "z80.bin", "bad.bin"):
            source = self._write_rom(name, self.ROMS[name])
            self._import(source)

        game_file.refresh_from_db()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertFalse(game_is_incomplete(self.pacman))
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), set(self._required()))
        self.assertEqual(GameFile.objects.count(), 1)
        members = {
            member.name: member for member in game_file.members.all()
        }
        for name in self._required():
            self.assertEqual(
                members[name].status, GameFileMember.Status.VALID, name
            )
        self.assertEqual(
            members["optional.bin"].status,
            GameFileMember.Status.OPTIONAL_MISSING,
        )
        self.assertEqual(
            members["201-s1.bin"].status,
            GameFileMember.Status.NODUMP,
        )

    def test_partial_zip_members_are_accumulated_into_the_canonical_set(self):
        source = self._write_zip(
            self.incoming / "partial-download.zip",
            {"pacman.6e": self.ROMS["pacman.6e"]},
        )

        result = self._import(source)

        target = self.root_path / "pacman.zip"
        self.assertEqual(result.written, [target])
        self.assertFalse(result.errors)
        self.assertTrue(source.exists())
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), ["pacman.6e"])
        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.INVALID)
        self.assertEqual(
            game_file.members.get(name="z80.bin").status,
            GameFileMember.Status.MISSING,
        )

    def test_partial_zip_members_are_added_to_a_new_archive_in_one_batch(self):
        source = self._write_zip(
            self.incoming / "partial-download.zip",
            {
                "pacman.6e": self.ROMS["pacman.6e"],
                "bios.bin": self.ROMS["bios.bin"],
            },
        )

        with patch(
            "apps.library.importing.shutil.copy2", wraps=shutil.copy2
        ) as copy:
            result = self._import(source)

        target = self.root_path / "pacman.zip"
        self.assertEqual(result.written, [target])
        copy.assert_not_called()
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.namelist(), ["pacman.6e", "bios.bin"]
            )
        self.assertFalse(target.with_name("pacman.zip.part").exists())

    def test_folder_import_keeps_a_complete_arcade_zip_whole(self):
        from apps.library.folder_import import import_folder

        self._write_zip(self.incoming / "pacman.zip", self._required())

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 1, result)
        self.assertEqual(result["unmatched"], 0, result)
        self.assertEqual(result["failed"], 0, result)
        target = self.root_path / "pacman.zip"
        self.assertTrue(target.exists())
        self.assertEqual(GameFile.objects.count(), 1)
        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.game_id, self.pacman.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), set(self._required()))

    def test_arcade_folder_import_matches_shared_device_rom(self):
        from apps.library.arcade import arcade_game_for_member
        from apps.library.folder_import import import_folder

        z80 = self.ROMS["z80.bin"]
        crc = f"{zlib.crc32(z80) & 0xFFFFFFFF:08X}"
        self._write_zip(self.incoming / "pacman.zip", self._required())
        game = arcade_game_for_member(
            self.platform, rom_name="z80.bin", crc=crc
        )
        preview = import_folder(self.incoming, dry_run=True)
        result = import_folder(self.incoming)
        self.assertEqual(game.pk, self.pacman.pk)
        self.assertEqual(preview["ready"], 1, preview)
        self.assertEqual(preview["failed"], 0, preview)
        self.assertEqual(result["imported"], 1, result)
        self.assertEqual(result["failed"], 0, result)
        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.game_id, self.pacman.pk)

    def test_folder_import_accumulates_loose_arcade_roms(self):
        from apps.library.folder_import import import_folder

        for name, data in self._required().items():
            self._write_rom(name, data)

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 4, result)
        self.assertEqual(result["unmatched"], 0, result)
        self.assertEqual(result["failed"], 0, result)
        target = self.root_path / "pacman.zip"
        self.assertTrue(target.exists())
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), set(self._required()))
        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(game_file.member_counts["missing"], 0)

        second = import_folder(self.incoming)
        self.assertEqual(second["imported"], 0, second)
        self.assertEqual(second["duplicates"], 4, second)

    def test_search_targets_specific_missing_arcade_members(self):
        from unittest.mock import patch

        from django.contrib.auth import get_user_model
        from django.test import Client

        from apps.indexers.auto import choose_best_release, verify_release
        from apps.indexers.models import Indexer
        from apps.indexers.services import (
            Release,
            search_indexer,
        )
        from apps.library.arcade import (
            arcade_missing_member_names,
            release_supplies_missing_arcade,
        )
        from apps.library.parts import game_is_incomplete

        for name in ("bios.bin", "z80.bin", "bad.bin"):
            self._import(self._write_rom(name, self.ROMS[name]))

        missing_names = arcade_missing_member_names(self.pacman)
        self.assertEqual(missing_names, ("pacman.6e",))
        self.assertTrue(game_is_incomplete(self.pacman))

        present = Release(
            indexer_id=1,
            indexer_name="Test",
            title="bios.bin",
            url="https://example.com/bios.bin",
            filename="bios.bin",
            protocol=Indexer.Protocol.DIRECT,
        )
        missing = Release(
            indexer_id=1,
            indexer_name="Test",
            title="pacman.6e",
            url="https://example.com/pacman.6e",
            filename="pacman.6e",
            protocol=Indexer.Protocol.DIRECT,
        )
        full = Release(
            indexer_id=1,
            indexer_name="Test",
            title="pacman.zip",
            url="https://example.com/pacman.zip",
            filename="pacman.zip",
            protocol=Indexer.Protocol.DIRECT,
        )
        self.assertFalse(
            release_supplies_missing_arcade(self.pacman, present)
        )
        self.assertTrue(
            release_supplies_missing_arcade(self.pacman, missing)
        )
        self.assertTrue(release_supplies_missing_arcade(self.pacman, full))
        self.assertEqual(
            choose_best_release(self.pacman, [present, missing]), missing
        )
        self.assertIsNone(choose_best_release(self.pacman, [present]))
        self.assertEqual(
            verify_release(self.pacman, present).status, "already"
        )
        self.assertEqual(
            verify_release(self.pacman, missing).status, "direct"
        )

        indexer = Indexer.objects.create(
            name="Arcade archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )

        def fake_json(url):
            if "advancedsearch" in url:
                return {
                    "response": {"docs": [{"identifier": "mame-set"}]}
                }
            return {
                "files": [
                    {"name": "pacman.6e", "size": "19"},
                    {"name": "unrelated.rom", "size": "5"},
                ]
            }

        with patch(
            "apps.indexers.services._fetch_json", side_effect=fake_json
        ):
            releases = search_indexer(indexer, self.pacman)

        self.assertEqual(
            [release.filename for release in releases], ["pacman.6e"]
        )

        user = get_user_model().objects.create_user(
            username="arcade-search", password="secret"
        )
        client = Client()
        client.force_login(user)
        detail = client.get(
            reverse("games:detail", args=[self.pacman.pk])
        )
        self.assertContains(detail, "Set integrity")
        self.assertContains(
            detail,
            reverse("games:auto_search", args=[self.pacman.pk]),
        )
        with patch(
            "apps.games.views.start_indexer_search",
            return_value=(None, True),
        ) as start:
            client.post(
                reverse("games:auto_search", args=[self.pacman.pk])
            )
            start.assert_called_once()

        self._import(
            self._write_rom("pacman.6e", self.ROMS["pacman.6e"])
        )
        self.pacman.refresh_from_db()
        self.assertFalse(game_is_incomplete(self.pacman))
        self.assertEqual(
            verify_release(self.pacman, full).status, "already"
        )
        self.assertIsNone(choose_best_release(self.pacman, [full]))
        detail = client.get(
            reverse("games:detail", args=[self.pacman.pk])
        )
        self.assertNotContains(
            detail,
            reverse("games:auto_search", args=[self.pacman.pk]),
        )

    def test_rename_arcade_zip_to_short_name_keeps_members_and_bytes(self):
        from apps.library.renaming import (
            apply_rename_plan,
            build_rename_plan,
        )

        old_path = self._write_zip(
            self.root_path / "Pac-Man (Midway).zip", self._required()
        )
        before = old_path.read_bytes()
        game_file = GameFile.objects.create(
            root=self.root,
            game=self.pacman,
            relative_path=old_path.name,
            file_name=old_path.name,
            extension=".zip",
            size_bytes=len(before),
        )
        member = GameFileMember.objects.create(
            game_file=game_file,
            name="pacman.6e",
            status=GameFileMember.Status.VALID,
            actual_size=len(self.ROMS["pacman.6e"]),
        )

        plan = build_rename_plan(self.platform)
        self.assertEqual(plan["counts"]["rename"], 1)
        self.assertEqual(plan["items"][0]["target"], "pacman.zip")

        result = apply_rename_plan(self.platform)

        self.assertEqual(result["renamed"], 1)
        target = self.root_path / "pacman.zip"
        self.assertFalse(old_path.exists())
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), before)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), set(self._required()))
        game_file.refresh_from_db()
        self.assertEqual(game_file.relative_path, "pacman.zip")
        self.assertEqual(game_file.file_name, "pacman.zip")
        member.refresh_from_db()
        self.assertEqual(member.name, "pacman.6e")
        self.assertEqual(member.game_file_id, game_file.pk)
        self.assertEqual(game_file.members.count(), 1)

    def test_duplicates_match_zip_members_across_container_compression(self):
        stored = self.root_path / "stored.zip"
        deflated = self.root_path / "deflated.zip"
        for path, compression in (
            (stored, zipfile.ZIP_STORED),
            (deflated, zipfile.ZIP_DEFLATED),
        ):
            with zipfile.ZipFile(path, "w", compression=compression) as archive:
                for member, data in self._required().items():
                    archive.writestr(member, data)
        keeper = GameFile.objects.create(
            root=self.root,
            game=self.pacman,
            relative_path="stored.zip",
            file_name="stored.zip",
            extension=".zip",
            size_bytes=stored.stat().st_size,
            crc32="AAAAAAAA",
        )
        duplicate = GameFile.objects.create(
            root=self.root,
            game=self.pacman,
            relative_path="deflated.zip",
            file_name="deflated.zip",
            extension=".zip",
            size_bytes=deflated.stat().st_size,
            crc32="BBBBBBBB",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["files"], 1)
        self.assertEqual(plan["items"][0]["keeper"]["id"], keeper.pk)
        self.assertEqual(plan["items"][0]["files"][0]["id"], duplicate.pk)

    def test_duplicates_require_identical_archive_bytes(self):
        pacman = self.pacman
        first_path = self.root_path / "pacman.zip"
        second_path = self.root_path / "copy" / "pacman.zip"
        second_path.parent.mkdir(parents=True)
        first_path.write_bytes(b"aaaa")
        second_path.write_bytes(b"bbbb")
        for path, relative in (
            (first_path, "pacman.zip"),
            (second_path, "copy/pacman.zip"),
        ):
            GameFile.objects.create(
                root=self.root,
                game=pacman,
                relative_path=relative,
                file_name=path.name,
                extension=".zip",
                size_bytes=4,
                crc32="DEADBEEF",
            )

        plan = build_duplicate_plan(self.platform)
        self.assertEqual(plan["counts"]["files"], 0)

        second_path.write_bytes(b"aaaa")
        plan = build_duplicate_plan(self.platform)
        self.assertEqual(plan["counts"]["files"], 1)


@unittest.skipUnless(shutil.which("chdman"), "chdman is not installed")
class ArcadeChdTests(TestCase):
    ROM = b"mslug-main-program"
    DISK = b"disk-data-" * 512

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        self.incoming = Path(self.tmp.name) / "incoming"
        self.incoming.mkdir()
        self.disk_sha1 = hashlib.sha1(self.DISK).hexdigest().upper()
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
            PRESERVARR_INTEGRITY_QUARANTINE_DIR=(
                str(Path(self.tmp.name) / "quarantine")
            ),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.mame_dat_source = "manual"
        self.platform.set_layout = "non-merged"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "mame_dat_source",
                "set_layout",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()
        xml_path = Path(self.tmp.name) / "mame-0289.xml"
        xml_path.write_text(self._listxml(), encoding="utf-8")
        import_dat_file(
            self.platform, xml_path, source=DatFile.Source.MAME
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self.mslug = Game.objects.get(
            platform=self.platform, short_name="mslug"
        )

    def _listxml(self) -> str:
        crc = f"{zlib.crc32(self.ROM) & 0xFFFFFFFF:08X}"
        sha1 = hashlib.sha1(self.ROM).hexdigest().upper()
        return f"""<?xml version="1.0"?>
<mame build="0.289">
  <machine name="mslug" runnable="yes">
    <description>Metal Slug - Super Vehicle-001</description>
    <year>1996</year>
    <manufacturer>Nazca</manufacturer>
    <rom name="201-p1.bin" size="{len(self.ROM)}" crc="{crc}" sha1="{sha1}"/>
    <disk name="disk1" sha1="{self.disk_sha1}" status="good" region="ide"/>
  </machine>
</mame>
"""

    def _make_chd(self, path: Path, data: bytes = DISK) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = Path(self.tmp.name) / f"{path.name}.raw"
        raw.write_bytes(data)
        result = subprocess.run(
            [
                "chdman",
                "createraw",
                "-i",
                str(raw),
                "-o",
                str(path),
                "-us",
                "512",
                "-hs",
                "512",
                "-f",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        raw.unlink(missing_ok=True)
        if result.returncode != 0:
            self.fail(f"chdman failed: {result.stderr or result.stdout}")
        return path

    def _write_zip(self, path: Path) -> Path:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("201-p1.bin", self.ROM)
        return path

    def test_scan_verifies_nested_chd_and_complete_set(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        self._write_zip(self.root_path / "mslug.zip")
        chd_path = self._make_chd(self.root_path / "mslug" / "disk1.chd")

        scan_root(self.root, fetch_covers=False)

        self.assertEqual(GameFile.objects.count(), 2)
        chd_file = GameFile.objects.get(relative_path="mslug/disk1.chd")
        self.assertEqual(chd_file.game_id, self.mslug.pk)
        self.assertEqual(
            chd_file.validation, GameFile.Validation.VALID
        )
        self.assertIn("MAME disk matches MAME 0.289", chd_file.validation_note)
        member = chd_file.members.get()
        self.assertEqual(member.name, "disk1")
        self.assertEqual(member.status, GameFileMember.Status.VALID)
        self.assertEqual(member.expected_sha1, self.disk_sha1)
        self.assertEqual(member.actual_sha1, self.disk_sha1)
        self.assertEqual(chd_file.size_bytes, chd_path.stat().st_size)

        user = get_user_model().objects.create_user(
            username="arcade-chd", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse("games:detail", args=[self.mslug.pk])
        )
        self.assertContains(response, "Complete set")
        self.assertContains(response, "Disc images (CHD)")
        self.assertContains(response, "disk1.chd")

    def test_deep_chd_verification_is_optional(self):
        from unittest.mock import patch

        from apps.library.discimages import DiscImageError
        from apps.library.verification import DatVerifier

        self._make_chd(self.root_path / "mslug" / "disk1.chd")
        with patch(
            "apps.library.verification.verify_chd_integrity"
        ) as verify:
            scan_root(self.root, fetch_covers=False)
        verify.assert_not_called()
        chd_file = GameFile.objects.get(relative_path="mslug/disk1.chd")
        self.assertEqual(chd_file.validation, GameFile.Validation.VALID)

        self.platform.mame_chd_deep_verify = True
        self.platform.save(update_fields=["mame_chd_deep_verify"])
        with patch(
            "apps.library.verification.verify_chd_integrity"
        ) as verify:
            scan_root(self.root, full=True, fetch_covers=False)
        verify.assert_called_once()
        chd_file.refresh_from_db()
        self.assertEqual(chd_file.validation, GameFile.Validation.VALID)
        self.assertIn("full verify passed", chd_file.validation_note)

        with patch(
            "apps.library.verification.verify_chd_integrity",
            side_effect=DiscImageError("bad hunks"),
        ):
            scan_root(self.root, full=True, fetch_covers=False)
        chd_file.refresh_from_db()
        self.assertEqual(
            chd_file.validation, GameFile.Validation.INVALID
        )
        self.assertIn("full verify failed", chd_file.validation_note)
        self.assertEqual(
            chd_file.members.get().status,
            GameFileMember.Status.HASH_MISMATCH,
        )
        verifier = DatVerifier(self.platform)
        self.assertTrue(verifier.deep_chd_verify)

    def test_missing_chd_marks_set_incomplete_and_search_targets_disk(self):
        from apps.indexers.auto import choose_best_release, verify_release
        from apps.indexers.models import Indexer
        from apps.indexers.services import Release
        from apps.library.arcade import (
            arcade_missing_disk_names,
            arcade_missing_member_names,
            release_supplies_missing_arcade,
        )
        from apps.library.parts import game_is_incomplete

        self._write_zip(self.root_path / "mslug.zip")
        scan_root(self.root, fetch_covers=False)

        self.assertEqual(
            arcade_missing_disk_names(self.mslug), ("disk1",)
        )
        self.assertIn("disk1", arcade_missing_member_names(self.mslug))
        self.assertTrue(game_is_incomplete(self.mslug))

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)
        missing = scan.issues.get(kind=IntegrityIssue.Kind.MISSING)
        self.assertTrue(missing.metadata["arcade"])
        self.assertEqual(missing.metadata["missing"][0]["name"], "disk1")
        self.assertEqual(
            missing.metadata["missing"][0]["file"], "disk1.chd"
        )

        disk_release = Release(
            indexer_id=1,
            indexer_name="Test",
            title="disk1.chd",
            url="https://example.com/disk1.chd",
            filename="disk1.chd",
            protocol=Indexer.Protocol.DIRECT,
        )
        rom_release = Release(
            indexer_id=1,
            indexer_name="Test",
            title="mslug.zip",
            url="https://example.com/mslug.zip",
            filename="mslug.zip",
            protocol=Indexer.Protocol.DIRECT,
        )
        self.assertTrue(
            release_supplies_missing_arcade(self.mslug, disk_release)
        )
        self.assertEqual(
            choose_best_release(self.mslug, [rom_release, disk_release]),
            disk_release,
        )
        self.assertEqual(
            verify_release(self.mslug, disk_release).status, "direct"
        )
        Indexer.objects.create(
            name="CHD archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )
        self.assertTrue(Indexer.objects.exists())

    def test_chd_hash_mismatch_is_invalid(self):
        chd_path = self._make_chd(
            self.root_path / "mslug" / "disk1.chd", b"wrong-" * 512
        )
        self.assertTrue(chd_path.exists())

        scan_root(self.root, fetch_covers=False)

        chd_file = GameFile.objects.get(relative_path="mslug/disk1.chd")
        self.assertEqual(chd_file.game_id, self.mslug.pk)
        self.assertEqual(
            chd_file.validation, GameFile.Validation.INVALID
        )
        self.assertIn("does not match", chd_file.validation_note)
        self.assertIn("Expected SHA1", chd_file.validation_note)
        member = chd_file.members.get()
        self.assertEqual(
            member.status, GameFileMember.Status.HASH_MISMATCH
        )
        self.assertIn("Expected SHA1", member.detail)

    def test_direct_import_installs_chd_in_machine_folder(self):
        from apps.library.importing import import_source

        source = self._make_chd(self.incoming / "download.chd")

        result = import_source(source, self.mslug)

        target = self.root_path / "mslug" / "disk1.chd"
        self.assertEqual(result.written, [target])
        self.assertFalse(result.errors)
        self.assertTrue(source.exists())
        self.assertEqual(target.read_bytes(), source.read_bytes())
        game_file = GameFile.objects.get(relative_path="mslug/disk1.chd")
        self.assertEqual(game_file.game_id, self.mslug.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(
            game_file.members.get().name, "disk1"
        )

    def test_folder_import_handles_zip_and_chd_for_same_game(self):
        from apps.library.folder_import import import_folder

        self._write_zip(self.incoming / "mslug.zip")
        self._make_chd(self.incoming / "disk1.chd")

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 2, result)
        self.assertEqual(result["failed"], 0, result)
        self.assertEqual(result["unmatched"], 0, result)
        self.assertTrue((self.root_path / "mslug.zip").exists())
        self.assertTrue((self.root_path / "mslug" / "disk1.chd").exists())
        self.assertEqual(GameFile.objects.count(), 2)
        self.assertFalse(
            GameFile.objects.exclude(
                validation=GameFile.Validation.VALID
            ).exists()
        )

    def test_rename_chd_to_machine_disk_layout_without_touching_file(self):
        from apps.library.renaming import (
            apply_rename_plan,
            build_rename_plan,
        )

        old_path = self._make_chd(self.root_path / "old-disk.chd")
        before = old_path.read_bytes()
        game_file = GameFile.objects.create(
            root=self.root,
            game=self.mslug,
            relative_path=old_path.name,
            file_name=old_path.name,
            extension=".chd",
            size_bytes=len(before),
        )
        member = GameFileMember.objects.create(
            game_file=game_file,
            name="disk1",
            status=GameFileMember.Status.VALID,
        )

        plan = build_rename_plan(self.platform)
        self.assertEqual(plan["counts"]["rename"], 1)
        self.assertEqual(plan["items"][0]["target"], "mslug/disk1.chd")

        result = apply_rename_plan(self.platform)

        self.assertEqual(result["renamed"], 1)
        target = self.root_path / "mslug" / "disk1.chd"
        self.assertFalse(old_path.exists())
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), before)
        game_file.refresh_from_db()
        self.assertEqual(game_file.relative_path, "mslug/disk1.chd")
        self.assertEqual(game_file.file_name, "disk1.chd")
        member.refresh_from_db()
        self.assertEqual(member.name, "disk1")


class ArcadeMergedLayoutTests(TestCase):
    PARENT_ROM = b"puckman-parent-rom"
    CLONE_ROM = b"pacman-clone-rom"
    CLONE_ALIAS = b"puckman-parent-rom"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        self.incoming = Path(self.tmp.name) / "incoming"
        self.incoming.mkdir()
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
            PRESERVARR_INTEGRITY_QUARANTINE_DIR=(
                str(Path(self.tmp.name) / "quarantine")
            ),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.mame_dat_source = "manual"
        self.platform.set_layout = "merged"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "mame_dat_source",
                "set_layout",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()
        xml_path = Path(self.tmp.name) / "mame-0289.xml"
        xml_path.write_text(self._listxml(), encoding="utf-8")
        import_dat_file(
            self.platform, xml_path, source=DatFile.Source.MAME
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self.parent = Game.objects.get(
            platform=self.platform, short_name="puckman"
        )
        self.clone = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )

    def _rom(self, name, data, *, extra=""):
        crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"
        sha1 = hashlib.sha1(data).hexdigest().upper()
        return (
            f'<rom name="{name}" size="{len(data)}" crc="{crc}" '
            f'sha1="{sha1}" {extra}/>'
        )

    def _listxml(self) -> str:
        p = self.PARENT_ROM
        c = self.CLONE_ROM
        return f"""<?xml version="1.0"?>
<mame build="0.289">
  <machine name="puckman" runnable="yes">
    <description>PuckMan (Japan set 1)</description>
    <year>1980</year>
    <manufacturer>Namco</manufacturer>
    {self._rom("pm1.6e", p)}
  </machine>
  <machine name="pacman" cloneof="puckman" runnable="yes">
    <description>Pac-Man (Midway)</description>
    <year>1980</year>
    <manufacturer>Namco (Midway license)</manufacturer>
    {self._rom("pacman.6e", c)}
    {self._rom("pm1_alias.6e", p, extra='merge="pm1.6e"')}
  </machine>
</mame>
"""

    def _merged_entries(self):
        return {
            "pm1.6e": self.PARENT_ROM,
            "pacman.6e": self.CLONE_ROM,
        }

    def _write_zip(self, path, entries):
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for member, data in entries.items():
                archive.writestr(member, data)
        return path

    def test_merged_parent_zip_verifies_family_and_clone_is_complete(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        from apps.library.arcade import (
            arcade_archive_machine,
            arcade_set_incomplete,
        )

        self._write_zip(
            self.root_path / "puckman.zip", self._merged_entries()
        )
        scan_root(self.root, fetch_covers=False)

        game_file = GameFile.objects.get(relative_path="puckman.zip")
        self.assertEqual(game_file.game_id, self.parent.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(
            set(
                game_file.members.filter(
                    status=GameFileMember.Status.VALID
                ).values_list("name", flat=True)
            ),
            set(self._merged_entries()),
        )
        self.assertEqual(arcade_archive_machine(self.clone), "puckman")
        self.assertFalse(arcade_set_incomplete(self.clone))
        self.assertFalse(arcade_set_incomplete(self.parent))
        self.parent.refresh_from_db()
        self.clone.refresh_from_db()
        self.assertEqual(self.parent.status, Game.Status.OWNED)
        self.assertEqual(self.clone.status, Game.Status.OWNED)

        user = get_user_model().objects.create_user(
            username="arcade-merged", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse("games:detail", args=[self.clone.pk])
        )
        self.assertContains(response, "Complete set")
        self.assertContains(response, "puckman.zip")

    def test_merged_clone_only_zip_is_invalid(self):
        self._write_zip(
            self.root_path / "pacman.zip",
            {
                "pacman.6e": self.CLONE_ROM,
                "pm1_alias.6e": self.CLONE_ALIAS,
            },
        )
        scan_root(self.root, fetch_covers=False)

        game_file = GameFile.objects.get(relative_path="pacman.zip")
        self.assertEqual(
            game_file.validation, GameFile.Validation.INVALID
        )
        self.assertIn("1 missing", game_file.validation_note)
        self.assertIn("pm1.6e", game_file.validation_note)

    def test_merged_import_and_folder_import_use_parent_archive(self):
        from apps.library.folder_import import import_folder
        from apps.library.importing import import_source

        source = self._write_zip(
            self.incoming / "download.zip", self._merged_entries()
        )
        result = import_source(source, self.clone)

        target = self.root_path / "puckman.zip"
        self.assertEqual(result.written, [target])
        self.assertFalse(result.errors)
        game_file = GameFile.objects.get(relative_path="puckman.zip")
        self.assertEqual(game_file.game_id, self.parent.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)

        # A second copy in a folder import is recognised as complete.
        folder = Path(self.tmp.name) / "folder"
        self._write_zip(folder / "puckman.zip", self._merged_entries())
        folder_result = import_folder(folder)

        self.assertEqual(folder_result["imported"], 0, folder_result)
        self.assertEqual(folder_result["unmatched"], 0, folder_result)
        self.assertEqual(folder_result["failed"], 0, folder_result)

    def test_merged_family_lookup_returns_family_games(self):
        from apps.library.arcade import (
            arcade_family_game_ids_for_platform,
            invalidate_arcade_index,
        )

        invalidate_arcade_index()
        ids = arcade_family_game_ids_for_platform(
            self.platform, ["pacman"]
        )
        self.assertEqual(ids, {self.parent.pk, self.clone.pk})

    def test_merged_folder_import_groups_parent_and_clone_members(self):
        from apps.library.folder_import import import_folder

        self._write_zip(
            self.incoming / "merged-set.zip", self._merged_entries()
        )

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 1, result)
        self.assertEqual(result["unmatched"], 0, result)
        self.assertEqual(result["failed"], 0, result)
        target = self.root_path / "puckman.zip"
        self.assertTrue(target.exists())
        self.assertFalse((self.root_path / "pacman.zip").exists())
        game_file = GameFile.objects.get(relative_path="puckman.zip")
        self.assertEqual(game_file.game_id, self.parent.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)

    def test_merged_rename_targets_parent_zip_without_touching_members(self):
        from apps.library.renaming import (
            apply_rename_plan,
            build_rename_plan,
        )

        old_path = self._write_zip(
            self.root_path / "download.zip", self._merged_entries()
        )
        before = old_path.read_bytes()
        game_file = GameFile.objects.create(
            root=self.root,
            game=self.clone,
            relative_path=old_path.name,
            file_name=old_path.name,
            extension=".zip",
            size_bytes=len(before),
        )

        plan = build_rename_plan(self.platform)
        self.assertEqual(plan["items"][0]["target"], "puckman.zip")

        result = apply_rename_plan(self.platform)

        self.assertEqual(result["renamed"], 1)
        target = self.root_path / "puckman.zip"
        self.assertTrue(target.exists())
        self.assertEqual(target.read_bytes(), before)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                set(archive.namelist()), set(self._merged_entries())
            )
        game_file.refresh_from_db()
        self.assertEqual(game_file.relative_path, "puckman.zip")


class ArcadeSampleTests(TestCase):
    ROM = b"samplegame-main"
    SAMPLES = {"credit": b"wav-credit-data", "boom": b"wav-boom-data"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        self.incoming = Path(self.tmp.name) / "incoming"
        self.incoming.mkdir()
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
            PRESERVARR_INTEGRITY_QUARANTINE_DIR=(
                str(Path(self.tmp.name) / "quarantine")
            ),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.mame_dat_source = "manual"
        self.platform.set_layout = "non-merged"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "mame_dat_source",
                "set_layout",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()
        xml_path = Path(self.tmp.name) / "mame-0289.xml"
        xml_path.write_text(self._listxml(), encoding="utf-8")
        import_dat_file(
            self.platform, xml_path, source=DatFile.Source.MAME
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self.game = Game.objects.get(
            platform=self.platform, short_name="samplegame"
        )

    def _listxml(self) -> str:
        crc = f"{zlib.crc32(self.ROM) & 0xFFFFFFFF:08X}"
        sha1 = hashlib.sha1(self.ROM).hexdigest().upper()
        return f"""<?xml version="1.0"?>
<mame build="0.289">
  <machine name="samplegame" runnable="yes" sampleof="samplegame">
    <description>Sample Game</description>
    <rom name="main.bin" size="{len(self.ROM)}" crc="{crc}" sha1="{sha1}"/>
    <sample name="credit"/>
    <sample name="boom"/>
  </machine>
</mame>
"""

    def _write_zip(self, path: Path, entries: dict) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return path

    def _write_rom(self) -> Path:
        return self._write_zip(
            self.root_path / "samplegame.zip", {"main.bin": self.ROM}
        )

    def _sample_entries(self):
        return {
            f"{name}.wav": data
            for name, data in self.SAMPLES.items()
        }

    def test_scan_verifies_sample_pack_and_detail_shows_samples(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        from apps.dats.models import DatMachine
        from apps.library.arcade import (
            arcade_missing_sample_names,
            arcade_sample_set,
        )
        from apps.library.parts import game_is_incomplete

        machine = DatMachine.objects.get(
            dat__platform=self.platform, name="samplegame"
        )
        self.assertEqual(machine.samples, ["credit", "boom"])
        self.assertEqual(
            arcade_sample_set(self.game), ("samplegame", ("credit", "boom"))
        )
        self._write_rom()
        self._write_zip(
            self.root_path / "samples" / "samplegame.zip",
            self._sample_entries(),
        )

        scan_root(self.root, fetch_covers=False)

        self.assertEqual(
            arcade_missing_sample_names(self.game), ()
        )
        self.assertFalse(game_is_incomplete(self.game))
        sample_file = GameFile.objects.get(
            relative_path="samples/samplegame.zip"
        )
        self.assertEqual(sample_file.game_id, self.game.pk)
        self.assertEqual(
            sample_file.validation, GameFile.Validation.VALID
        )
        self.assertIn("MAME samples match", sample_file.validation_note)
        members = {
            member.name: member for member in sample_file.members.all()
        }
        self.assertEqual(set(members), {"credit", "boom"})
        for member in members.values():
            self.assertEqual(
                member.expected_state, "sample"
            )
            self.assertEqual(member.status, GameFileMember.Status.VALID)

        user = get_user_model().objects.create_user(
            username="arcade-samples", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse("games:detail", args=[self.game.pk])
        )
        self.assertContains(response, "Complete set")
        self.assertContains(response, "Audio samples")
        self.assertContains(response, "samples/samplegame.zip")
        self.assertContains(response, "All sample files present")

    def test_missing_samples_mark_set_incomplete_and_integrity(self):
        from apps.library.arcade import arcade_missing_sample_names

        self._write_rom()
        scan_root(self.root, fetch_covers=False)

        self.assertEqual(
            arcade_missing_sample_names(self.game), ("credit", "boom")
        )
        scan = run_integrity_scan(IntegrityScan.objects.create().pk)
        missing = scan.issues.get(kind=IntegrityIssue.Kind.MISSING)
        self.assertTrue(missing.metadata["samples"])
        self.assertEqual(
            [item["name"] for item in missing.metadata["missing"]],
            ["credit", "boom"],
        )
        self.assertEqual(
            missing.metadata["missing"][0]["file"],
            "samples/samplegame.zip",
        )

    def test_direct_and_folder_import_samples_to_canonical_path(self):
        from apps.library.folder_import import import_folder
        from apps.library.importing import import_source

        source = self._write_zip(
            self.incoming / "download.zip", self._sample_entries()
        )
        result = import_source(source, self.game)

        target = self.root_path / "samples" / "samplegame.zip"
        self.assertEqual(result.written, [target])
        self.assertFalse(result.errors)
        self.assertTrue(source.exists())
        game_file = GameFile.objects.get(
            relative_path="samples/samplegame.zip"
        )
        self.assertEqual(game_file.game_id, self.game.pk)
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)

        folder = Path(self.tmp.name) / "folder"
        self._write_zip(
            folder / "samplegame.zip", self._sample_entries()
        )
        scanned = scan_root(self.root, fetch_covers=False)
        self.assertEqual(scanned.status, "completed")

        folder_result = import_folder(folder)

        self.assertEqual(folder_result["failed"], 0, folder_result)
        self.assertEqual(folder_result["unmatched"], 0, folder_result)
        self.assertEqual(
            GameFile.objects.filter(
                relative_path="samples/samplegame.zip"
            ).count(),
            1,
        )

    def test_mame_detail_renders_sample_game(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        self._write_rom()
        scan_root(self.root, fetch_covers=False)
        user = get_user_model().objects.create_user(
            username="arcade-fast-detail", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse("games:detail", args=[self.game.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sample Game")

    def test_rename_sample_pack_to_canonical_layout(self):
        from apps.library.renaming import (
            apply_rename_plan,
            build_rename_plan,
        )

        old_path = self._write_zip(
            self.root_path / "samples" / "old-pack.zip",
            self._sample_entries(),
        )
        before = old_path.read_bytes()
        game_file = GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path="samples/old-pack.zip",
            file_name="old-pack.zip",
            extension=".zip",
            size_bytes=len(before),
        )
        member = GameFileMember.objects.create(
            game_file=game_file,
            name="credit",
            status=GameFileMember.Status.VALID,
            expected_state="sample",
        )

        plan = build_rename_plan(self.platform)
        self.assertEqual(
            plan["items"][0]["target"], "samples/samplegame.zip"
        )

        result = apply_rename_plan(self.platform)

        self.assertEqual(result["renamed"], 1)
        target = self.root_path / "samples" / "samplegame.zip"
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), before)
        game_file.refresh_from_db()
        self.assertEqual(
            game_file.relative_path, "samples/samplegame.zip"
        )
        member.refresh_from_db()
        self.assertEqual(member.name, "credit")
