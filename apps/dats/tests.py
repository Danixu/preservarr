import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.dats.game_sync import sync_games_from_dat
from apps.dats.models import DatFile, DatGame
from apps.dats.parsers import parse_clone_list, parse_dat
from apps.dats.sources import source_for
from apps.dats.sync import import_dat_file, sync_platform_dat
from apps.games.models import Game
from apps.platforms.models import Platform

TEXT_DAT = """clrmamepro (
    name "Nintendo - Super Nintendo Entertainment System"
    description "Test DAT"
    version "2026.12.08"
    extensions "sfc"
)

game (
    name "Super Mario World (USA)"
    region "USA"
    rom ( name "Super Mario World (USA).sfc" size 524288 crc 5A9E3B79 md5 AABB sha1 CCDD )
)

game (
    name "Super Mario World (Japan)"
    cloneof "Super Mario World (USA)"
    region "Japan"
    rom ( name "Super Mario World (Japan).sfc" size 524288 crc 11223344 )
)

game (
    name "Chrono Trigger (USA)"
    region "USA"
    rom ( name "Chrono Trigger (USA).sfc" size 4194304 crc 2D206BF7 )
)
"""

XML_DAT = """<?xml version="1.0"?>
<datafile>
  <header>
    <name>Nintendo - Super Nintendo Entertainment System</name>
    <version>2026.12.08</version>
  </header>
  <game name="Super Mario World (USA)" region="USA">
    <description>Super Mario World (USA)</description>
    <rom name="Super Mario World (USA).sfc" size="524288" crc="5A9E3B79"/>
  </game>
  <game name="Super Mario World (Japan)" cloneof="Super Mario World (USA)">
    <rom name="Super Mario World (Japan).sfc" size="524288" crc="11223344"/>
  </game>
</datafile>
"""

CLONE_LIST = json.dumps(
    {
        "description": {"name": "Nintendo - Super Nintendo Entertainment System"},
        "variants": [
            {
                "group": "Super Mario World",
                "titles": [
                    {"searchTerm": "Super Mario World"},
                    {"searchTerm": "Super Mario World (Japan)"},
                ],
            }
        ],
    }
)


class DatParserTests(TestCase):
    def test_parse_text_dat_with_crc_and_cloneof(self):
        parsed = parse_dat(TEXT_DAT)
        self.assertEqual(parsed.version, "2026.12.08")
        self.assertEqual(len(parsed.entries), 3)
        entry = parsed.entries[0]
        self.assertEqual(entry.crc, "5A9E3B79")
        self.assertEqual(entry.region, "USA")
        clone = parsed.entries[1]
        self.assertEqual(clone.cloneof, "Super Mario World (USA)")

    def test_parse_xml_pc_dat(self):
        parsed = parse_dat(XML_DAT)
        self.assertEqual(len(parsed.entries), 2)
        self.assertEqual(parsed.entries[0].crc, "5A9E3B79")
        self.assertEqual(parsed.entries[1].cloneof, "Super Mario World (USA)")

    def test_parse_clone_list(self):
        mapping = parse_clone_list(CLONE_LIST)
        self.assertEqual(mapping["super mario world"], "Super Mario World")


class DatImportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.platform = Platform.objects.get(slug="snes")
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, content):
        path = Path(self.tmp.name) / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_import_dat_with_clone_list(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)

        result = import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )

        self.assertEqual(result["status"], "imported")
        self.assertEqual(result["entries"], 3)
        dat_file = DatFile.objects.get(platform=self.platform)
        self.assertEqual(dat_file.entry_count, 3)
        entry = DatGame.objects.get(dat=dat_file, name="Super Mario World (USA)")
        self.assertEqual(entry.crc, "5A9E3B79")
        self.assertEqual(entry.variant_group, "Super Mario World")
        # 1G1R is a hard filter: only the USA release of Mario World is stored.
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World (USA)",
                status=Game.Status.MISSING,
            ).exists()
        )
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World (Japan)",
            ).exists()
        )

    def test_regional_variants_group_but_editions_stay_separate(self):
        dat = """clrmamepro (
    name "Nintendo - Super Nintendo Entertainment System"
    version "2026.12.08"
)

game (
    name "Ms. Pac-Man (USA) (Namco)"
    region "USA"
    rom ( name "Ms. Pac-Man (USA) (Namco).sfc" size 128 crc 11111111 )
)

game (
    name "Ms. Pac-Man (Europe) (Namco)"
    region "Europe"
    rom ( name "Ms. Pac-Man (Europe) (Namco).sfc" size 128 crc 22222222 )
)

game (
    name "Ms. Pac-Man (USA) (Tengen)"
    region "USA"
    rom ( name "Ms. Pac-Man (USA) (Tengen).sfc" size 128 crc 33333333 )
)
"""
        dat_path = self._write("pacman.dat", dat)

        import_dat_file(self.platform, dat_path)

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertIn("Ms. Pac-Man (USA) (Namco)", titles)
        self.assertIn("Ms. Pac-Man (USA) (Tengen)", titles)
        self.assertEqual(
            {title for title in titles if "Namco" in title},
            {"Ms. Pac-Man (USA) (Namco)"},
        )

    def _ten_yard_dat(self):
        dat = """clrmamepro (
    name "Nintendo - Nintendo Entertainment System"
    version "2026.12.08"
)

game (
    name "10-Yard Fight (Japan) (En)"
    region "Japan"
    rom ( name "10-Yard Fight (Japan) (En).nes" size 128 crc 11111111 )
)

game (
    name "10-Yard Fight (Japan) (En) (Rev 1)"
    region "Japan"
    rom ( name "10-Yard Fight (Japan) (En) (Rev 1).nes" size 128 crc 22222222 )
)

game (
    name "10-Yard Fight (USA) (Retro-Bit Generations)"
    region "USA"
    rom ( name "10-Yard Fight (USA) (Retro-Bit Generations).nes" size 128 crc 33333333 )
)

game (
    name "10-Yard Fight (USA, Europe)"
    region "USA / Europe"
    rom ( name "10-Yard Fight (USA, Europe).nes" size 128 crc 44444444 )
)
"""
        return self._write("ten-yard.dat", dat)

    def test_1g1r_groups_regional_releases_but_keeps_editions(self):
        import_dat_file(self.platform, self._ten_yard_dat())

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        # 1G1R selects the best region for each regional group. Revision
        # tags are left for the separate version-grouping filter.
        self.assertEqual(
            titles,
            {
                "10-Yard Fight (Japan) (En) (Rev 1)",
                "10-Yard Fight (USA) (Retro-Bit Generations)",
                "10-Yard Fight (USA, Europe)",
            },
        )

        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 3
        )

    def test_platform_can_disable_grouping_for_every_release(self):
        self.platform.group_variants = False
        self.platform.save(update_fields=["group_variants"])

        import_dat_file(self.platform, self._ten_yard_dat())

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertEqual(
            titles,
            {
                "10-Yard Fight (Japan) (En)",
                "10-Yard Fight (Japan) (En) (Rev 1)",
                "10-Yard Fight (USA) (Retro-Bit Generations)",
                "10-Yard Fight (USA, Europe)",
            },
        )

        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 4
        )

    def _version_dat(self):
        dat = """clrmamepro (
    name "Nintendo - Super Nintendo Entertainment System"
    version "2026.12.08"
)

game (
    name "Version Game (USA)"
    region "USA"
    rom ( name "Version Game (USA).sfc" size 128 crc 11111111 )
)

game (
    name "Version Game (USA) (Proto 1)"
    region "USA"
    rom ( name "Version Game (USA) (Proto 1).sfc" size 128 crc 22222222 )
)

game (
    name "Version Game (USA) (Proto 2)"
    region "USA"
    rom ( name "Version Game (USA) (Proto 2).sfc" size 128 crc 33333333 )
)

game (
    name "Version Game (Europe) (Proto 1)"
    region "Europe"
    rom ( name "Version Game (Europe) (Proto 1).sfc" size 128 crc 44444444 )
)

game (
    name "Version Game (USA) (Retro-Bit Generations)"
    region "USA"
    rom ( name "Version Game (USA) (Retro-Bit Generations).sfc" size 128 crc 55555555 )
)
"""
        return self._write("version-game.dat", dat)

    def test_version_grouping_keeps_one_prototype_family(self):
        self.platform.group_variants = False
        self.platform.group_game_versions = True
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )

        import_dat_file(self.platform, self._version_dat())

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertEqual(
            titles,
            {
                "Version Game (USA)",
                "Version Game (Europe) (Proto 1)",
                "Version Game (USA) (Retro-Bit Generations)",
            },
        )

    def test_version_grouping_can_be_disabled(self):
        self.platform.group_variants = False
        self.platform.save(update_fields=["group_variants"])

        import_dat_file(self.platform, self._version_dat())

        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 5
        )

    def test_platform_can_keep_every_release_without_grouping(self):
        self.platform.group_variants = False
        self.platform.save(update_fields=["group_variants"])
        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)

        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertEqual(
            titles,
            {
                "Super Mario World (USA)",
                "Super Mario World (Japan)",
                "Chrono Trigger (USA)",
            },
        )

    def test_sync_games_preserves_existing_status(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        import_dat_file(self.platform, dat_path)
        game = Game.objects.get(
            platform=self.platform, title="Chrono Trigger (USA)"
        )
        game.status = Game.Status.OWNED
        game.save(update_fields=["status"])

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 0)
        game.refresh_from_db()
        self.assertEqual(game.status, Game.Status.OWNED)
        # The Japan release is a regional variant of the USA game even
        # without a clone list, so 1G1R keeps only one of them.
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)


    def test_new_games_follow_platform_monitoring_policy(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        Game.objects.filter(platform=self.platform).delete()
        self.platform.monitored = False
        self.platform.search_missing = True
        self.platform.save(update_fields=["monitored", "search_missing"])

        import_dat_file(self.platform, dat_path)

        games = Game.objects.filter(platform=self.platform)
        self.assertEqual(games.count(), 2)
        self.assertFalse(games.filter(monitored=True).exists())
        self.assertEqual(
            games.filter(status=Game.Status.MISSING).count(), 2
        )

    def test_sync_removes_games_missing_from_dat(self):
        from apps.library.models import GameFile, RootFolder

        dat_path = self._write("test.dat", TEXT_DAT)
        manual = Game.objects.create(
            title="Manual Only Game", platform=self.platform
        )
        root = RootFolder.objects.create(
            path=self.tmp.name, platform=self.platform
        )
        game_file = GameFile.objects.create(
            root=root,
            game=manual,
            relative_path="Manual Only Game.sfc",
            file_name="Manual Only Game.sfc",
        )

        import_dat_file(self.platform, dat_path)

        self.assertFalse(
            Game.objects.filter(pk=manual.pk).exists()
        )
        game_file.refresh_from_db()
        self.assertIsNone(game_file.game)

    def test_changing_priority_updates_stored_games(self):
        from apps.core.models import AppSetting

        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)
        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform, title="Super Mario World (Japan)"
            ).exists()
        )

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_regions = [
            "japan",
            "usa",
            "europe",
            "world",
        ]
        settings.save(update_fields=["one_game_one_rom_regions"])

        result = sync_games_from_dat(self.platform)

        self.assertGreaterEqual(result["removed"], 1)
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform, title="Super Mario World (Japan)"
            ).exists()
        )
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform, title="Super Mario World (USA)"
            ).exists()
        )
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform, title="Chrono Trigger (USA)"
            ).exists()
        )

    def test_reapplying_filter_is_idempotent(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)
        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)

    def test_disabling_filter_restores_full_catalogue(self):
        from apps.core.models import AppSetting

        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)
        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = False
        settings.save(update_fields=["one_game_one_rom_enabled"])

        sync_games_from_dat(self.platform)

        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 3)


class DatSyncTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.platform = Platform.objects.get(slug="snes")
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reapply_ignores_unsaved_dat_file(self):
        """A failed download leaves an unsaved DatFile on the relation cache."""
        from apps.dats.game_sync import reapply_one_game_one_rom

        DatFile(platform=self.platform)
        self.assertFalse(DatFile.objects.filter(platform=self.platform).exists())

        result = reapply_one_game_one_rom(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertEqual(result["dat_entries"], 0)

    @patch("apps.dats.sync._request")
    def test_sync_downloads_and_then_uses_conditional_request(self, request):
        request.side_effect = [
            {
                "content": TEXT_DAT.encode(),
                "etag": '"dat"',
                "last_modified": "Wed, 08 Dec 2026 10:00:00 GMT",
            },
            {
                "content": CLONE_LIST.encode(),
                "etag": '"clone"',
                "last_modified": "",
            },
        ]

        result = sync_platform_dat(self.platform)

        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["entries"], 3)
        dat_file = DatFile.objects.get(platform=self.platform)
        self.assertEqual(dat_file.version, "2026.12.08")
        self.assertEqual(dat_file.etag, '"dat"')
        self.assertEqual(dat_file.clone_list_etag, '"clone"')
        self.assertEqual(DatGame.objects.filter(dat=dat_file).count(), 3)

        request.reset_mock()
        request.side_effect = None
        request.return_value = {
            "content": None,
            "etag": '"dat"',
            "last_modified": "Wed, 08 Dec 2026 10:00:00 GMT",
        }
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(result["entries"], 3)

    def test_platforms_without_source_are_unsupported(self):
        platform = Platform.objects.get(slug="switch")
        DatFile.objects.filter(platform=platform).delete()
        result = sync_platform_dat(platform)
        self.assertEqual(result["status"], "unsupported")

    def test_arcade_and_amstrad_sources_are_available(self):
        arcade = source_for("arcade")
        self.assertIsNotNone(arcade)
        self.assertEqual(arcade.source, "mame")
        self.assertTrue(arcade.dat_url.endswith("/metadat/mame/MAME.dat"))

        acpc = source_for("acpc")
        self.assertIsNotNone(acpc)
        self.assertEqual(acpc.source, "tosec")
        self.assertTrue(
            acpc.dat_url.endswith("/metadat/tosec/Amstrad%20-%20CPC.dat")
        )

        gx4000 = source_for("amstrad-gx4000")
        self.assertIsNotNone(gx4000)
        self.assertEqual(gx4000.source, "tosec")
        self.assertTrue(
            gx4000.dat_url.endswith(
                "/metadat/tosec/Amstrad%20-%20GX4000.dat"
            )
        )

    def test_dat_file_records_last_check(self):
        dat_file = DatFile.objects.create(
            platform=self.platform,
            name="Cached",
            checksum="abc",
            entry_count=10,
            checked_at=timezone.now(),
        )
        self.assertEqual(dat_file.entry_count, 10)
        self.assertIsNotNone(dat_file.checked_at)

    @patch("apps.dats.sync._request")
    def test_manual_import_is_not_overwritten(self, request):
        DatFile.objects.create(
            platform=self.platform,
            name="Official P/C XML",
            source=DatFile.Source.MANUAL,
            entry_count=42,
        )
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "manual")
        self.assertEqual(result["entries"], 42)
        request.assert_not_called()
