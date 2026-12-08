import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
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
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.IMPORTED)
        self.assertTrue(HistoryEvent.objects.filter(event_type="scanned").exists())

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
        self.assertEqual(self.game.status, Game.Status.IMPORTED)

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
            username="tester", password="secret"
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

    @patch("apps.library.services.scan_platform")
    def test_worker_updates_job_and_notifies(self, scan_platform):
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
