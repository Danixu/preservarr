import hashlib
import tempfile
import zipfile
import zlib
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.dats.models import DatFile
from apps.dats.sync import import_dat_file
from apps.games.models import Game
from apps.library.models import GameFile, RootFolder
from apps.library.services import scan_root
from apps.platforms.models import Platform


class IncompleteSetDetectionTests(TestCase):
    SHARED = b"shared-rom-content"
    UNIQUE = b"unique-rom-content"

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
        self.parent = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )
        self.clone = Game.objects.get(
            platform=self.platform, short_name="puckman"
        )

    def _rom(self, name, data):
        crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"
        sha1 = hashlib.sha1(data).hexdigest().upper()
        return (
            f'<rom name="{name}" size="{len(data)}" crc="{crc}" '
            f'sha1="{sha1}"/>'
        )

    def _listxml(self):
        shared = self._rom("shared.bin", self.SHARED)
        unique = self._rom("unique.bin", self.UNIQUE)
        return f"""<?xml version="1.0"?>
<mame build="0.289">
  <machine name="pacman" runnable="yes">
    <description>Pac-Man (Midway)</description>
    {shared}
    {unique}
  </machine>
  <machine name="puckman" cloneof="pacman" runnable="yes">
    <description>PuckMan (Japan)</description>
    {shared}
    {unique}
  </machine>
</mame>
"""

    def _write_zip(self, path: Path, entries: dict) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return path

    def _scan(self):
        scan_root(self.root, fetch_covers=False)
        self.parent.refresh_from_db()
        self.clone.refresh_from_db()

    def test_scan_marks_owned_partial_arcade_set_incomplete(self):
        self._write_zip(
            self.root_path / "pacman.zip", {"unique.bin": self.UNIQUE}
        )

        self._scan()

        self.assertEqual(self.parent.status, Game.Status.OWNED)
        self.assertTrue(self.parent.set_incomplete)
        self.assertIn("shared.bin", self.parent.missing_parts)

    def test_platform_listing_shows_incomplete_set_badge_and_count(self):
        self._write_zip(
            self.root_path / "pacman.zip", {"unique.bin": self.UNIQUE}
        )
        self._scan()
        user = get_user_model().objects.create_user(
            username="completion-ui", password="secret"
        )
        client = Client()
        client.force_login(user)

        listing = client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(listing, "Incomplete set")
        self.assertContains(listing, "Incomplete (1)")
        detail = client.get(
            reverse("games:detail", args=[self.parent.pk])
        )
        self.assertContains(detail, "Files needed to complete this set")
        self.assertContains(detail, "shared.bin")
        self.assertContains(detail, "Complete from owned games")
        self.assertContains(
            detail, reverse("games:complete_set", args=[self.parent.pk])
        )

        platforms = client.get(reverse("platforms:list"))
        self.assertContains(platforms, "incomplete sets")

    def test_complete_set_copies_missing_zip_member_from_owned_clone(self):
        self._write_zip(
            self.root_path / "pacman.zip",
            {"unique.bin": self.UNIQUE},
        )
        self._write_zip(
            self.root_path / "puckman.zip",
            {"shared.bin": self.SHARED, "unique.bin": self.UNIQUE},
        )
        self._scan()
        self.assertTrue(self.parent.set_incomplete)
        user = get_user_model().objects.create_user(
            username="completion-copy", password="secret"
        )
        client = Client()
        client.force_login(user)

        response = client.post(
            reverse("games:complete_set", args=[self.parent.pk]),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.parent.refresh_from_db()
        self.assertFalse(self.parent.set_incomplete)
        self.assertEqual(self.parent.missing_parts, [])
        with zipfile.ZipFile(self.root_path / "pacman.zip") as archive:
            names = set(archive.namelist())
            self.assertIn("shared.bin", names)
            self.assertIn("unique.bin", names)
            self.assertEqual(archive.read("shared.bin"), self.SHARED)
            self.assertEqual(archive.read("unique.bin"), self.UNIQUE)

    def test_auto_detect_setting_disables_persisted_incomplete_flag(self):
        self.platform.auto_detect_incomplete_sets = False
        self.platform.save(update_fields=["auto_detect_incomplete_sets"])
        self._write_zip(
            self.root_path / "pacman.zip", {"unique.bin": self.UNIQUE}
        )

        self._scan()

        self.assertFalse(self.parent.set_incomplete)
        self.assertEqual(self.parent.missing_parts, [])

    def test_show_romset_badge_setting_hides_badge_and_modal(self):
        self._write_zip(
            self.root_path / "pacman.zip", {"unique.bin": self.UNIQUE}
        )
        self._scan()
        user = get_user_model().objects.create_user(
            username="completion-badge", password="secret"
        )
        client = Client()
        client.force_login(user)

        self.platform.show_romset_badge = False
        self.platform.save(update_fields=["show_romset_badge"])
        games_index = client.get(reverse("games:list"))
        self.assertNotContains(games_index, "romset-badge-static")
        self.assertNotContains(games_index, "Set: non-merged")
        platform_detail = client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertNotContains(platform_detail, "data-romset-layout-open")
        self.assertNotContains(platform_detail, "data-romset-modal")
        platform_games = client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertNotContains(platform_games, "data-romset-layout-open")
        self.assertNotContains(platform_games, "data-romset-modal")
        platforms = client.get(reverse("platforms:list"))
        self.assertNotContains(platforms, "romset-badge-static")

        self.platform.show_romset_badge = True
        self.platform.save(update_fields=["show_romset_badge"])
        games_index = client.get(reverse("games:list"))
        self.assertContains(games_index, "romset-badge-static")
        platform_detail = client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertContains(platform_detail, "data-romset-layout-open")
        self.assertContains(platform_detail, "data-romset-modal")
        platform_games = client.get(
            reverse("games:platform", args=[self.platform.pk])
        )
        self.assertContains(platform_games, "data-romset-layout-open")
        self.assertContains(platform_games, "data-romset-modal")

    def test_platform_form_exposes_completion_settings(self):
        user = get_user_model().objects.create_user(
            username="completion-settings", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse("platforms:edit", args=[self.platform.pk])
        )
        self.assertContains(response, 'name="auto_detect_incomplete_sets"')
        self.assertContains(
            response, 'name="auto_complete_missing_zip_files"'
        )
        self.assertContains(response, 'name="show_romset_badge"')

    def test_auto_complete_setting_fills_partial_set_after_scan(self):
        self.platform.auto_complete_missing_zip_files = True
        self.platform.save(update_fields=["auto_complete_missing_zip_files"])
        self._write_zip(
            self.root_path / "pacman.zip", {"unique.bin": self.UNIQUE}
        )
        self._write_zip(
            self.root_path / "puckman.zip",
            {"shared.bin": self.SHARED, "unique.bin": self.UNIQUE},
        )

        self._scan()

        self.assertFalse(self.parent.set_incomplete)
        with zipfile.ZipFile(self.root_path / "pacman.zip") as archive:
            self.assertEqual(
                set(archive.namelist()), {"shared.bin", "unique.bin"}
            )

    def test_completion_refresh_reports_auto_completed_games(self):
        from apps.library.completion import refresh_platform_completion

        self._write_zip(
            self.root_path / "pacman.zip", {"unique.bin": self.UNIQUE}
        )
        self._write_zip(
            self.root_path / "puckman.zip",
            {"shared.bin": self.SHARED, "unique.bin": self.UNIQUE},
        )
        self._scan()
        self.assertTrue(self.parent.set_incomplete)
        self.platform.auto_complete_missing_zip_files = True
        self.platform.save(update_fields=["auto_complete_missing_zip_files"])
        completed = []

        refresh_platform_completion(
            self.platform, on_auto_complete=completed.append
        )

        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0], {self.parent.pk})
        self.parent.refresh_from_db()
        self.assertFalse(self.parent.set_incomplete)


class MultiPartCompletionDetectionTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "multi"
        self.root_path.mkdir(parents=True)
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
        )
        override.enable()
        self.addCleanup(override.disable)
        from apps.dats.models import DatFile, DatGame
        from apps.library.models import RootFolder
        from apps.platforms.models import Platform

        self.platform = Platform.objects.create(
            name="Multi Completion",
            managed=True,
            extensions=".bin",
            folder_name="multi",
        )
        dat = DatFile.objects.create(
            platform=self.platform, name="Multi", is_primary=True
        )
        for disc in ("Disc 1", "Disc 2"):
            DatGame.objects.create(
                dat=dat,
                name=f"Action Game (USA) ({disc})",
                rom_name=f"Action Game (USA) ({disc}).bin",
                crc="AAAAAAAA" if disc == "Disc 1" else "BBBBBBBB",
                region="USA",
            )
        self.game = Game.objects.create(
            title="Action Game",
            platform=self.platform,
            region=Game.Region.USA,
            status=Game.Status.OWNED,
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        path = self.root_path / "Action Game (USA) (Disc 1).bin"
        path.write_bytes(b"disc1")
        GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path="Action Game (USA) (Disc 1).bin",
            file_name="Action Game (USA) (Disc 1).bin",
            extension=".bin",
            size_bytes=4,
        )

    def test_scan_marks_multipart_release_incomplete_and_lists_missing(self):
        scan_root(self.root, fetch_covers=False)
        self.game.refresh_from_db()
        self.assertTrue(self.game.set_incomplete)
        self.assertEqual(self.game.missing_parts, ["Disc 2"])

    def test_complete_set_copies_missing_part_from_other_owned_game(self):
        other = Game.objects.create(
            title="Action Game",
            platform=self.platform,
            region=Game.Region.USA,
            status=Game.Status.OWNED,
        )
        other_root_path = Path(self.tmp.name) / "other-multi"
        other_root_path.mkdir(parents=True)
        other_root = RootFolder.objects.create(
            path=str(other_root_path), platform=self.platform
        )
        second = other_root_path / "Action Game (USA) (Disc 2).bin"
        second.write_bytes(b"disc2")
        GameFile.objects.create(
            root=other_root,
            game=other,
            relative_path="Action Game (USA) (Disc 2).bin",
            file_name="Action Game (USA) (Disc 2).bin",
            extension=".bin",
            size_bytes=5,
        )
        user = get_user_model().objects.create_user(
            username="completion-multipart", password="secret"
        )
        client = Client()
        client.force_login(user)

        response = client.post(
            reverse("games:complete_set", args=[self.game.pk]),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.game.refresh_from_db()
        self.assertFalse(self.game.set_incomplete)
        self.assertEqual(self.game.missing_parts, [])
        copied = self.root_path / "Action Game (USA) (Disc 2).bin"
        self.assertEqual(copied.read_bytes(), b"disc2")
        self.assertEqual(
            GameFile.objects.filter(
                game=self.game,
                file_name="Action Game (USA) (Disc 2).bin",
            ).count(),
            1,
        )

