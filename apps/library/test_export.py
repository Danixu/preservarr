import json
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.games.models import Game
from apps.library.export import export_emulationstation, export_retroarch
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


class MetadataExportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.override = override_settings(
            MEDIA_ROOT=self.root / "media",
            PRESERVARR_LIBRARY_PATH=str(self.root / "library"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.platform = Platform.objects.create(
            name="Export Platform",
            slug="export-platform",
            folder_name="export-platform",
            managed=True,
        )
        self.root_folder = RootFolder.objects.create(
            path=str(self.root / "library" / "export-platform"),
            platform=self.platform,
        )
        self.game = Game.objects.create(
            title="Export Game",
            platform=self.platform,
            status=Game.Status.OWNED,
            release_year=1994,
            developer="Developer",
            publisher="Publisher",
            genre="Platform",
            description="A game.",
        )
        self.rom = self.root_folder.path + "/Export Game.zip"
        Path(self.rom).parent.mkdir(parents=True, exist_ok=True)
        Path(self.rom).write_bytes(b"rom")
        GameFile.objects.create(
            root=self.root_folder,
            game=self.game,
            relative_path="Export Game.zip",
            file_name="Export Game.zip",
            extension=".zip",
            crc32="ABCDEF12",
        )

    def test_emulationstation_gamelist(self):
        target = export_emulationstation(self.platform, self.root / "es")

        content = target.read_text()
        self.assertIn("<name>Export Game</name>", content)
        self.assertIn("./Export Game.zip", content)
        self.assertIn("<developer>Developer</developer>", content)

    def test_retroarch_playlist(self):
        target = export_retroarch(self.platform, self.root / "ra")

        data = json.loads(target.read_text())
        self.assertEqual(data["version"], "1.5")
        self.assertEqual(data["items"][0]["label"], "Export Game")
        self.assertEqual(data["items"][0]["crc32"], "ABCDEF12")

    def test_export_command(self):
        call_command(
            "export_metadata",
            "--platform",
            self.platform.slug,
            "--output",
            str(self.root / "export"),
        )

        output = self.root / "export" / "export-platform"
        self.assertTrue((output / "gamelist.xml").is_file())
        self.assertTrue((output / "Export Platform.lpl").is_file())
