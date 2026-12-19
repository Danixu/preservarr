import hashlib
import tempfile
import zipfile
import zlib
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.models import IntegrityIssue, IntegrityScan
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
        self.assertContains(response, "z80.bin")
        self.assertContains(response, "Missing")
        self.assertContains(response, "MAME set does not match")
        self.assertContains(response, "1 missing")
