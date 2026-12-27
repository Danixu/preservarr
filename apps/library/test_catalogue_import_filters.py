import tempfile
import zlib
from pathlib import Path

from django.test import TestCase, override_settings

from apps.core.models import AppSetting
from apps.dats.game_sync import sync_games_from_dat
from apps.dats.models import DatFile, DatGame
from apps.games.models import Game
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


class CatalogueImportFilterTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.incoming = self.base / "incoming"
        self.incoming.mkdir()
        override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        override.enable()
        self.addCleanup(override.disable)

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = [
            "spain",
            "europe",
            "usa",
            "world",
        ]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        self.platform = Platform.objects.create(
            name="Filtered NES",
            extensions=".nes",
            folder_name="filtered-nes",
            import_format="zip",
            compression_level=1,
            group_variants=True,
            group_game_versions=True,
            use_global_one_game_one_rom=True,
        )
        self.dat = DatFile.objects.create(
            platform=self.platform, name="Filtered", is_primary=True
        )
        self.payloads = {
            "spain": (b"spain-rom", "Same Game (Spain)"),
            "japan": (b"japan-rom", "Same Game (Japan)"),
            "taiwan": (b"taiwan-rom", "Same Game (Taiwan)"),
        }
        self.entries = {}
        for key, (payload, title) in self.payloads.items():
            self.entries[key] = DatGame.objects.create(
                dat=self.dat,
                name=title,
                rom_name=f"{title}.nes",
                crc=f"{zlib.crc32(payload) & 0xFFFFFFFF:08X}",
                region={"spain": "Spain", "japan": "Japan", "taiwan": "Taiwan"}[key],
            )
        sync_games_from_dat(self.platform, self.dat)
        self.game = Game.objects.get(platform=self.platform)

    def test_sync_persists_catalogue_selection_on_dat_entries(self):
        self.entries["spain"].refresh_from_db()
        self.entries["japan"].refresh_from_db()
        self.entries["taiwan"].refresh_from_db()
        self.assertTrue(self.entries["spain"].selected)
        self.assertFalse(self.entries["japan"].selected)
        self.assertFalse(self.entries["taiwan"].selected)

    def test_folder_import_ignores_excluded_entries(self):
        from apps.library.folder_import import import_folder

        for key in ("spain", "japan", "taiwan"):
            payload, title = self.payloads[key]
            (self.incoming / f"{title}.nes").write_bytes(payload)

        result = import_folder(self.incoming)

        self.assertEqual(result["imported"], 1, result)
        self.assertEqual(result["unmatched"], 2, result)
        self.assertEqual(self.game.files.count(), 1)
        self.assertEqual(
            GameFile.objects.filter(game__isnull=True).count(), 0
        )

    def test_direct_import_ignores_excluded_entry_for_selected_game(self):
        from apps.library.importing import import_source

        payload, title = self.payloads["japan"]
        source = self.incoming / f"{title}.nes"
        source.write_bytes(payload)

        result = import_source(source, self.game)

        self.assertFalse(result.written, result.errors)
        self.assertEqual(self.game.files.count(), 0)
        self.assertEqual(
            GameFile.objects.filter(game__isnull=True).count(), 0
        )

    def test_scan_ignores_excluded_entry_instead_of_indexing_unmatched(self):
        from apps.library.services import scan_root

        root_path = self.base / "library" / "filtered-nes"
        root_path.mkdir(parents=True)
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        payload, title = self.payloads["japan"]
        (root_path / f"{title}.nes").write_bytes(payload)
        payload, title = self.payloads["spain"]
        (root_path / f"{title}.nes").write_bytes(payload)

        scan = scan_root(root)

        self.assertEqual(scan.status, "completed")
        self.assertEqual(GameFile.objects.filter(game__isnull=True).count(), 0)
        self.assertEqual(GameFile.objects.filter(game=self.game).count(), 1)
        self.assertEqual(GameFile.objects.count(), 1)

    def test_reapply_updates_selection_and_database(self):
        from apps.dats.game_sync import reapply_one_game_one_rom

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_regions = ["japan", "spain", "europe", "usa"]
        settings.save(update_fields=["one_game_one_rom_regions"])

        reapply_one_game_one_rom(self.platform)

        self.entries["spain"].refresh_from_db()
        self.entries["japan"].refresh_from_db()
        self.assertFalse(self.entries["spain"].selected)
        self.assertTrue(self.entries["japan"].selected)
        game = Game.objects.get(platform=self.platform)
        self.assertEqual(game.title, "Same Game")
        self.assertEqual(game.region, Game.Region.JAPAN)
