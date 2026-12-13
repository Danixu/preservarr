import tempfile
import zlib
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import BackgroundJob, IntegrityIssue, IntegrityScan
from apps.dats.models import DatFile, DatGame
from apps.games.models import Game
from apps.library.integrity import (
    ignore_issue,
    quarantine_issue,
    run_integrity_scan,
)
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


def crc32(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"


class IntegrityTestCase(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root_path = Path(self.temp.name) / "library"
        self.root_path.mkdir()
        self.override = override_settings(
            DATA_DIR=Path(self.temp.name) / "data",
            PRESERVARR_INTEGRITY_QUARANTINE_DIR=(
                Path(self.temp.name) / "quarantine"
            ),
            PRESERVARR_INTEGRITY_CHECKPOINT_INTERVAL=2,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.platform = Platform.objects.create(
            name="Integrity Platform",
            slug="integrity-platform",
            managed=True,
        )
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self.dat = DatFile.objects.create(platform=self.platform)

    def add_game(self, title: str) -> Game:
        return Game.objects.create(
            title=title,
            platform=self.platform,
            status=Game.Status.OWNED,
        )

    def add_dat_entry(
        self, name: str, data: bytes, rom_name: str = "rom.bin"
    ) -> DatGame:
        return DatGame.objects.create(
            dat=self.dat,
            name=name,
            rom_name=rom_name,
            crc=crc32(data),
        )

    def add_file(
        self,
        relative: str,
        data: bytes,
        game=None,
        *,
        ignored: bool = False,
    ) -> GameFile:
        path = self.root_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return GameFile.objects.create(
            root=self.root,
            game=game,
            relative_path=relative,
            file_name=path.name,
            extension=path.suffix,
            size_bytes=len(data),
            ignored=ignored,
        )


class IntegrityScanTests(IntegrityTestCase):
    def test_valid_file_is_marked_and_not_flagged(self):
        data = b"valid rom"
        game = self.add_game("Valid Game")
        self.add_dat_entry(game.title, data)
        game_file = self.add_file("Valid Game.bin", data, game)

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        self.assertEqual(scan.status, IntegrityScan.Status.COMPLETED)
        game_file.refresh_from_db()
        self.assertEqual(game_file.validation, GameFile.Validation.VALID)
        self.assertEqual(scan.issues.count(), 0)

    def test_corrupt_file_is_reported(self):
        data = b"expected rom"
        game = self.add_game("Corrupt Game")
        self.add_dat_entry(game.title, data)
        self.add_file("Corrupt Game.bin", b"different data", game)

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        issue = scan.issues.get(kind=IntegrityIssue.Kind.CORRUPT)
        self.assertEqual(issue.kind, IntegrityIssue.Kind.CORRUPT)

    def test_missing_file_is_reported(self):
        game = self.add_game("Missing Game")
        game_file = self.add_file("Missing Game.bin", b"data", game)
        game_file.full_path.unlink()

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        issue = scan.issues.get(kind=IntegrityIssue.Kind.CORRUPT)
        self.assertEqual(issue.kind, IntegrityIssue.Kind.CORRUPT)
        self.assertIn("missing", issue.detail)

    def test_duplicate_files_are_reported(self):
        data = b"duplicate rom"
        game = self.add_game("Duplicate Game")
        self.add_dat_entry(game.title, data)
        self.add_file("Duplicate Game.bin", data, game)
        self.add_file("Duplicate Game copy.bin", data, game)

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        self.assertTrue(
            scan.issues.filter(kind=IntegrityIssue.Kind.DUPLICATE).exists()
        )

    def test_missing_expected_dat_file_is_reported(self):
        data = b"first rom"
        second = b"second rom"
        game = self.add_game("Multi Game")
        self.add_dat_entry(game.title, data, "first.bin")
        self.add_dat_entry(game.title, second, "second.bin")
        self.add_file("Multi Game.bin", data, game)

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        issue = scan.issues.get(kind=IntegrityIssue.Kind.MISSING)
        self.assertEqual(issue.game, game)
        self.assertEqual(len(issue.metadata["missing"]), 1)

    def test_file_linked_to_the_wrong_game_is_reported(self):
        data = b"belongs to game a"
        game_a = self.add_game("Game A")
        game_b = self.add_game("Game B")
        self.add_dat_entry(game_a.title, data)
        self.add_file("Game B.bin", data, game_b)

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        issue = scan.issues.get(kind=IntegrityIssue.Kind.MISNAMED)
        self.assertEqual(issue.game, game_b)

    def test_unlinked_valid_file_is_unexpected(self):
        data = b"unlinked rom"
        game = self.add_game("Linked Game")
        self.add_dat_entry(game.title, data)
        self.add_file("orphan.bin", data, None)

        scan = run_integrity_scan(IntegrityScan.objects.create().pk)

        issue = scan.issues.get(kind=IntegrityIssue.Kind.UNEXPECTED)
        self.assertIsNone(issue.game)

    def test_cancelled_scan_keeps_its_checkpoint(self):
        game = self.add_game("Cancel Game")
        self.add_file("Cancel Game.bin", b"data", game)
        self.add_file("Cancel Game 2.bin", b"data 2", game)
        scan = IntegrityScan.objects.create()
        calls = {"count": 0}

        def cancel():
            calls["count"] += 1
            return calls["count"] > 1

        result = run_integrity_scan(scan.pk, cancel_check=cancel)

        self.assertEqual(result.status, IntegrityScan.Status.CANCELLED)
        self.assertGreaterEqual(result.progress_current, 0)

    def test_quarantine_moves_the_file(self):
        data = b"bad rom"
        game = self.add_game("Quarantine Game")
        self.add_dat_entry(game.title, data)
        game_file = self.add_file(
            "Quarantine Game.bin", b"wrong content", game
        )
        scan = run_integrity_scan(IntegrityScan.objects.create().pk)
        issue = scan.issues.get(kind=IntegrityIssue.Kind.CORRUPT)

        destination = quarantine_issue(issue)

        self.assertFalse(game_file.full_path.exists())
        self.assertTrue(Path(destination).is_file())
        self.assertFalse(GameFile.objects.filter(pk=game_file.pk).exists())
        game.refresh_from_db()
        self.assertEqual(game.status, Game.Status.MISSING)
        issue.refresh_from_db()
        self.assertEqual(issue.status, IntegrityIssue.Status.QUARANTINED)

    def test_ignore_marks_the_issue(self):
        data = b"bad rom"
        game = self.add_game("Ignore Game")
        self.add_dat_entry(game.title, data)
        self.add_file("Ignore Game.bin", b"wrong", game)
        scan = run_integrity_scan(IntegrityScan.objects.create().pk)
        issue = scan.issues.get(kind=IntegrityIssue.Kind.CORRUPT)

        ignore_issue(issue)

        issue.refresh_from_db()
        self.assertEqual(issue.status, IntegrityIssue.Status.IGNORED)
        self.assertIsNotNone(issue.resolved_at)


class IntegrityViewTests(IntegrityTestCase):
    def setUp(self):
        super().setUp()
        user_model = get_user_model()
        self.admin = user_model.objects.create_user(
            username="integrity-admin", password="secret", is_staff=True
        )
        self.editor = user_model.objects.create_user(
            username="integrity-editor", password="secret"
        )

    def test_administrator_can_open_integrity(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:integrity"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Library integrity")
        self.assertContains(response, "Problems")

    def test_editor_cannot_open_integrity(self):
        self.client.force_login(self.editor)

        response = self.client.get(reverse("core:integrity"))

        self.assertEqual(response.status_code, 403)

    def test_run_queues_an_integrity_job(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("core:integrity_run"))

        self.assertRedirects(response, reverse("core:integrity"))
        job = BackgroundJob.objects.get(kind=BackgroundJob.Kind.INTEGRITY)
        self.assertEqual(job.user, self.admin)
        self.assertIn("scan_id", job.data)

    def test_quarantine_action_from_the_page(self):
        data = b"expected"
        game = self.add_game("Page Game")
        self.add_dat_entry(game.title, data)
        game_file = self.add_file("Page Game.bin", b"wrong", game)
        scan = run_integrity_scan(IntegrityScan.objects.create().pk)
        issue = scan.issues.get(kind=IntegrityIssue.Kind.CORRUPT)
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("core:integrity_issue_action", args=[issue.pk]),
            {"action": "quarantine"},
        )

        self.assertRedirects(response, reverse("core:integrity"))
        self.assertFalse(GameFile.objects.filter(pk=game_file.pk).exists())
        issue.refresh_from_db()
        self.assertEqual(issue.status, IntegrityIssue.Status.QUARANTINED)

    def test_issue_filters_are_applied(self):
        data = b"expected"
        game = self.add_game("Filter Game")
        self.add_dat_entry(game.title, data)
        self.add_file("Filter Game.bin", b"wrong", game)
        run_integrity_scan(IntegrityScan.objects.create().pk)
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("core:integrity"), {"kind": "corrupt", "status": "open"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Corrupt or unreadable")
