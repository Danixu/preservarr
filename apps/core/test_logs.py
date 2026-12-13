import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.core.logs import read_logs


class LogReaderTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs_dir = Path(self.tmp.name)
        (self.logs_dir / "preservarr.log").write_text(
            "[2026-12-13 10:00:00] INFO apps.core: Started\n"
            "[2026-12-13 10:01:00] WARNING apps.indexers: Slow provider\n"
            "[2026-12-13 10:02:00] ERROR apps.tasks: Job failed\n",
            encoding="utf-8",
        )
        (self.logs_dir / "preservarr.log.1").write_text(
            "[2026-12-12 09:00:00] INFO apps.core: Previous log\n",
            encoding="utf-8",
        )

    def test_reads_current_log_and_filters_by_level(self):
        with override_settings(LOGS_DIR=self.logs_dir):
            result = read_logs(level="WARNING")

        self.assertEqual(result["selected"], "preservarr.log")
        self.assertEqual(len(result["lines"]), 1)
        self.assertIn("Slow provider", result["lines"][0])

    def test_filters_by_text_and_selects_rotated_file(self):
        with override_settings(LOGS_DIR=self.logs_dir):
            result = read_logs(
                file_name="preservarr.log.1", query="previous"
            )

        self.assertEqual(result["selected"], "preservarr.log.1")
        self.assertEqual(len(result["lines"]), 1)
        self.assertIn("Previous log", result["lines"][0])


class LogViewTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="logs-admin", password="secret", is_staff=True
        )
        self.editor = get_user_model().objects.create_user(
            username="logs-editor", password="secret"
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs_dir = Path(self.tmp.name)
        (self.logs_dir / "preservarr.log").write_text(
            "[2026-12-13 10:00:00] INFO apps.core: Visible log line\n",
            encoding="utf-8",
        )

    def test_administrator_can_read_logs(self):
        self.client.force_login(self.admin)
        with override_settings(LOGS_DIR=self.logs_dir):
            response = self.client.get(reverse("core:logs"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Visible log line")

    def test_editor_cannot_read_logs(self):
        self.client.force_login(self.editor)
        with override_settings(LOGS_DIR=self.logs_dir):
            response = self.client.get(reverse("core:logs"))

        self.assertEqual(response.status_code, 403)
