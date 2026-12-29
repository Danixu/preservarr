import io
import shutil
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import (
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse
from django.utils import timezone

from apps.core.backups import (
    BackupError,
    backup_directory,
    backup_path,
    create_backup,
    list_backups,
    prune_backups,
    restore_backup,
    storage_usage,
    validate_backup,
)
from apps.core.models import AppSetting, BackgroundJob


class BackupTestCase(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data_dir = self.root / "data"
        self.media_root = self.data_dir / "media"
        self.dats_dir = self.data_dir / "dats"
        self.backup_dir = self.data_dir / "backups"
        for directory in (
            self.media_root / "covers",
            self.dats_dir,
            self.backup_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        (self.media_root / "covers" / "game.png").write_bytes(b"cover")
        (self.dats_dir / "snes.dat").write_text("clrmamepro (name test)")
        (self.dats_dir / "snes.clones.json").write_text("{}")
        self.override = override_settings(
            DATA_DIR=self.data_dir,
            MEDIA_ROOT=self.media_root,
            PRESERVARR_BACKUP_DIR=self.backup_dir,
            PRESERVARR_BACKUP_INCLUDE_MEDIA=True,
            PRESERVARR_BACKUP_INCLUDE_DATS=True,
            PRESERVARR_BACKUP_RETENTION=3,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)


class BackupArchiveTests(BackupTestCase):
    def test_create_backup_contains_files(self):
        from django.db import connection

        result = create_backup(include_database=False)

        path = self.backup_dir / result["name"]
        self.assertTrue(path.is_file())
        self.assertEqual(result["engine"], connection.vendor)
        self.assertFalse(result["database"])
        self.assertEqual(result["files"]["media"]["files"], 1)
        self.assertEqual(result["files"]["dats"]["files"], 2)

        manifest = validate_backup(path)
        self.assertEqual(
            manifest["preservarr_version"], settings.PRESERVARR_VERSION
        )

        with tarfile.open(path, "r:gz") as archive:
            names = set(archive.getnames())
        self.assertIn("manifest.json", names)
        self.assertIn("config/settings.json", names)
        self.assertIn("files/media/covers/game.png", names)
        self.assertIn("files/dats/snes.dat", names)

    def test_list_backups_and_storage_usage(self):
        first = create_backup(include_database=False)
        second = create_backup(include_database=False)

        backups = list_backups()
        self.assertEqual(len(backups), 2)
        self.assertTrue(all(entry["valid"] for entry in backups))
        self.assertEqual(
            {entry["name"] for entry in backups},
            {first["name"], second["name"]},
        )
        usage = storage_usage()
        self.assertEqual(usage["count"], 2)
        self.assertGreater(usage["bytes"], 0)

    def test_prune_keeps_only_the_requested_number(self):
        for _index in range(4):
            create_backup(include_database=False)

        removed = prune_backups(keep=2)

        self.assertEqual(len(removed), 2)
        remaining = [
            path
            for path in self.backup_dir.glob("preservarr-backup-*.tar.gz")
        ]
        self.assertEqual(len(remaining), 2)

    def test_invalid_archive_is_rejected(self):
        path = self.backup_dir / "broken.tar.gz"
        path.write_bytes(b"not a tarball")

        with self.assertRaises(BackupError):
            validate_backup(path)

    def test_archive_with_path_traversal_is_rejected(self):
        path = self.backup_dir / "unsafe.tar.gz"
        manifest = {
            "format": 1,
            "preservarr_version": settings.PRESERVARR_VERSION,
            "created_at": timezone.now().isoformat(),
            "database": None,
            "files": {},
        }
        with tarfile.open(path, "w:gz") as archive:
            info = tarfile.TarInfo("manifest.json")
            payload = __import__("json").dumps(manifest).encode()
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
            evil = tarfile.TarInfo("../evil.txt")
            evil.size = 4
            archive.addfile(evil, io.BytesIO(b"evil"))

        with self.assertRaises(BackupError):
            validate_backup(path)

    def test_backup_from_another_engine_is_rejected(self):
        path = self.backup_dir / "postgres.tar.gz"
        manifest = {
            "format": 1,
            "preservarr_version": settings.PRESERVARR_VERSION,
            "created_at": timezone.now().isoformat(),
            "database": {
                "engine": "postgresql",
                "path": "database/database.dump",
            },
            "files": {},
        }
        with tarfile.open(path, "w:gz") as archive:
            payload = __import__("json").dumps(manifest).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
            dump = tarfile.TarInfo("database/database.dump")
            dump.size = 5
            archive.addfile(dump, io.BytesIO(b"PGDMP"))

        with self.assertRaises(BackupError):
            validate_backup(path)

    def test_backup_name_cannot_escape_the_directory(self):
        with self.assertRaises(BackupError):
            backup_path("../outside.tar.gz")

    def test_postgres_dump_uses_pg_dump(self):
        from unittest.mock import patch

        from apps.core.backups import _dump_database

        staging = self.root / "pg-stage"
        staging.mkdir()
        calls = []

        def fake_run(executable, args):
            calls.append((executable, args))
            target = staging / "database" / "database.dump"
            target.write_bytes(b"PGDMP")
            return ""

        with patch(
            "apps.core.backups._engine", return_value="postgresql"
        ), patch("apps.core.backups._run_pg", side_effect=fake_run):
            result = _dump_database(staging)

        self.assertEqual(result["engine"], "postgresql")
        self.assertEqual(result["path"], "database/database.dump")
        self.assertEqual(calls[0][0], "pg_dump")
        self.assertIn("--format=custom", calls[0][1])

    def test_missing_postgres_tools_are_reported(self):
        from unittest.mock import patch

        from apps.core.backups import _run_pg

        with patch("apps.core.backups.shutil.which", return_value=None):
            with self.assertRaises(BackupError):
                _run_pg("pg_dump", [])

    def test_management_command_creates_a_backup(self):
        output = io.StringIO()

        call_command("backup", "--no-database", stdout=output)

        self.assertIn("Backup written to", output.getvalue())
        self.assertEqual(storage_usage()["count"], 1)


class BackupRestoreTests(BackupTestCase):
    def test_restore_files_only_swaps_media_and_dats(self):
        result = create_backup(include_database=False)
        (self.media_root / "covers" / "game.png").write_bytes(b"changed")
        (self.media_root / "covers" / "extra.png").write_bytes(b"extra")
        (self.dats_dir / "snes.dat").write_text("changed")

        restored = restore_backup(self.backup_dir / result["name"])

        self.assertFalse(restored["database_restored"])
        self.assertEqual(
            (self.media_root / "covers" / "game.png").read_bytes(), b"cover"
        )
        self.assertFalse((self.media_root / "covers" / "extra.png").exists())
        self.assertEqual(
            (self.dats_dir / "snes.dat").read_text(),
            "clrmamepro (name test)",
        )
        self.assertTrue(
            (self.backup_dir / restored["safety_backup"]).is_file()
        )

class PostgresConnectionResetTests(SimpleTestCase):
    def test_restore_reset_closes_django_connections_and_pg_pools(self):
        from apps.core import backups

        postgres = Mock(vendor="postgresql")
        sqlite = Mock(vendor="sqlite")
        with patch.object(backups.connections, "close_all") as close_all, patch.object(
            backups.connections, "all", return_value=[postgres, sqlite]
        ):
            backups._reset_postgres_connections()

        close_all.assert_called_once_with()
        postgres.close_pool.assert_called_once_with()
        sqlite.close_pool.assert_not_called()


class BackupDatabaseRestoreTests(TransactionTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.override = override_settings(
            DATA_DIR=self.data_dir,
            MEDIA_ROOT=self.data_dir / "media",
            PRESERVARR_BACKUP_DIR=self.data_dir / "backups",
            PRESERVARR_BACKUP_INCLUDE_MEDIA=False,
            PRESERVARR_BACKUP_INCLUDE_DATS=False,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

    def test_restore_replaces_database_contents(self):
        from django.db import connection

        if connection.vendor == "postgresql" and not shutil.which("pg_dump"):
            self.skipTest("PostgreSQL client tools are not installed.")
        setting = AppSetting.get_solo()
        setting.instance_name = "Before"
        setting.save()
        result = create_backup()

        path = backup_directory() / result["name"]
        self.assertTrue(result["database"])
        manifest = validate_backup(path)
        self.assertEqual(manifest["database"]["engine"], connection.vendor)
        with tarfile.open(path, "r:gz") as archive:
            self.assertIn(manifest["database"]["path"], archive.getnames())

        setting.instance_name = "After"
        setting.save()

        restored = restore_backup(
            backup_directory() / result["name"]
        )

        self.assertTrue(restored["database_restored"])
        setting.refresh_from_db()
        self.assertEqual(setting.instance_name, "Before")


class BackupJobTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="backup-job", password="secret", is_staff=True
        )

    def test_backup_job_records_success(self):
        from unittest.mock import patch

        from apps.core.tasks import _run_backup

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.BACKUP,
            user=self.user,
            message="Waiting",
        )
        with patch(
            "apps.core.backups.create_backup",
            return_value={
                "name": "preservarr-backup-test.tar.gz",
                "size": 1024,
                "created_at": timezone.now().isoformat(),
                "engine": "sqlite",
                "database": True,
                "files": {},
            },
        ), patch("apps.core.backups.prune_backups", return_value=[]):
            _run_backup(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertIn("preservarr-backup-test.tar.gz", job.message)
        self.assertEqual(job.progress_current, 1)

    def test_backup_job_records_errors(self):
        from unittest.mock import patch

        from apps.core.tasks import _run_backup

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.BACKUP,
            user=self.user,
            message="Waiting",
        )
        with patch(
            "apps.core.backups.create_backup",
            side_effect=BackupError("disk full"),
        ):
            _run_backup(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.ERROR)
        self.assertIn("disk full", job.message)


class BackupViewTests(BackupTestCase):
    def setUp(self):
        super().setUp()
        user_model = get_user_model()
        self.admin = user_model.objects.create_user(
            username="backup-admin", password="secret", is_staff=True
        )
        self.editor = user_model.objects.create_user(
            username="backup-editor", password="secret"
        )

    def test_administrator_can_open_backups(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("core:backups"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Available backups")
        self.assertContains(response, "Restore a backup")

    def test_editor_cannot_open_backups(self):
        self.client.force_login(self.editor)

        response = self.client.get(reverse("core:backups"))

        self.assertEqual(response.status_code, 403)

    def test_create_queues_a_background_job(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("core:backup_create"))

        self.assertRedirects(response, reverse("core:backups"))
        job = BackgroundJob.objects.get(kind=BackgroundJob.Kind.BACKUP)
        self.assertEqual(job.user, self.admin)
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)

    def test_download_and_delete(self):
        result = create_backup(include_database=False)
        self.client.force_login(self.admin)

        download = self.client.get(
            reverse("core:backup_download", args=[result["name"]])
        )
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download["Content-Disposition"])
        self.assertTrue(b"".join(download.streaming_content))
        # Close the file without sending ``request_finished``, which would
        # drop the connection held open by the test transaction.
        if download.file_to_stream is not None:
            download.file_to_stream.close()

        deletion = self.client.post(
            reverse("core:backup_delete", args=[result["name"]])
        )
        self.assertRedirects(deletion, reverse("core:backups"))
        self.assertFalse((self.backup_dir / result["name"]).exists())

    def test_restore_requires_confirmation(self):
        result = create_backup(include_database=False)
        (self.media_root / "covers" / "game.png").write_bytes(b"changed")
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("core:backup_restore"), {"name": result["name"]}
        )

        self.assertRedirects(response, reverse("core:backups"))
        self.assertEqual(
            (self.media_root / "covers" / "game.png").read_bytes(),
            b"changed",
        )

    def test_upload_restores_a_backup(self):
        result = create_backup(include_database=False)
        archive = (self.backup_dir / result["name"]).read_bytes()
        (self.media_root / "covers" / "game.png").write_bytes(b"changed")
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("core:backup_restore"),
            {
                "archive": SimpleUploadedFile(
                    "upload.tar.gz", archive, content_type="application/gzip"
                ),
                "confirm": "yes",
            },
        )

        self.assertRedirects(response, reverse("core:backups"))
        self.assertEqual(
            (self.media_root / "covers" / "game.png").read_bytes(), b"cover"
        )

    def test_upload_rejects_oversized_archive(self):
        result = create_backup(include_database=False)
        archive = (self.backup_dir / result["name"]).read_bytes()
        (self.media_root / "covers" / "game.png").write_bytes(b"changed")
        self.client.force_login(self.admin)

        with override_settings(PRESERVARR_MAX_BACKUP_UPLOAD_BYTES=10):
            response = self.client.post(
                reverse("core:backup_restore"),
                {
                    "archive": SimpleUploadedFile(
                        "upload.tar.gz",
                        archive,
                        content_type="application/gzip",
                    ),
                    "confirm": "yes",
                },
            )

        self.assertRedirects(response, reverse("core:backups"))
        self.assertEqual(
            (self.media_root / "covers" / "game.png").read_bytes(),
            b"changed",
        )

    def test_upload_rejects_non_gzip_archive(self):
        (self.media_root / "covers" / "game.png").write_bytes(b"changed")
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("core:backup_restore"),
            {
                "archive": SimpleUploadedFile(
                    "upload.tar.gz",
                    b"not a gzip archive",
                    content_type="application/gzip",
                ),
                "confirm": "yes",
            },
        )

        self.assertRedirects(response, reverse("core:backups"))
        self.assertEqual(
            (self.media_root / "covers" / "game.png").read_bytes(),
            b"changed",
        )
