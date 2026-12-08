import tempfile
from pathlib import Path

from django.test import TestCase

from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.library.services import normalize_title, scan_root
from apps.platforms.models import Platform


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
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.IMPORTED)
        self.assertTrue(HistoryEvent.objects.filter(event_type="scanned").exists())

    def test_scan_missing_folder_marks_failure(self):
        self.root.path = str(Path(self.tmp.name) / "missing")
        self.root.save()
        scan = scan_root(self.root)
        self.assertEqual(scan.status, LibraryScan.Status.FAILED)
        self.root.refresh_from_db()
        self.assertFalse(self.root.accessible)
