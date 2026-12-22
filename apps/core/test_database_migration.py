import io
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase

from apps.core.database_migration import (
    DatabaseMigrationError,
    _applied_migrations_from_sqlite,
    _ordered_tables,
    _read_sqlite_tables,
    _validate_source_columns,
    migrate_sqlite_to_postgres,
)

BASE_DIR = Path(__file__).resolve().parents[2]


class DatabaseMigrationHelperTests(SimpleTestCase):
    def test_reads_sqlite_tables_and_columns(self):
        source = sqlite3.connect(":memory:")
        self.addCleanup(source.close)
        source.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, name TEXT)")
        source.execute("CREATE VIRTUAL TABLE IF NOT EXISTS sample_fts USING fts5(text)")
        source.execute(
            "CREATE TABLE django_migrations "
            "(id INTEGER PRIMARY KEY, app TEXT, name TEXT, applied TEXT)"
        )
        source.execute(
            "INSERT INTO django_migrations (app, name, applied) "
            "VALUES ('core', '0001_initial', '2026-01-01')"
        )

        tables = _read_sqlite_tables(source)

        self.assertEqual(tables["sample"], ["id", "name"])
        self.assertIn("sample_fts", tables)
        self.assertEqual(
            _applied_migrations_from_sqlite(source),
            {("core", "0001_initial")},
        )

    def test_rejects_sqlite_file_without_migrations(self):
        source = sqlite3.connect(":memory:")
        self.addCleanup(source.close)

        with self.assertRaises(DatabaseMigrationError):
            _applied_migrations_from_sqlite(source)

    def test_validate_columns_reports_mismatch(self):
        with self.assertRaises(DatabaseMigrationError) as context:
            _validate_source_columns(
                {"entries": ["id", "old_name"]},
                {"entries"},
                {"entries": ["id", "name"]},
            )

        self.assertIn("missing columns: name", str(context.exception))

    def test_validate_columns_rejects_missing_table(self):
        with self.assertRaises(DatabaseMigrationError):
            _validate_source_columns({}, {"entries"}, {"entries": ["id"]})

    def test_non_postgres_target_is_rejected(self):
        if connection.vendor == "postgresql":
            self.skipTest("This check only applies to non-PostgreSQL targets.")

        with self.assertRaises(DatabaseMigrationError):
            migrate_sqlite_to_postgres("/tmp/does-not-matter.sqlite3")

    def test_command_rejects_non_postgres_target(self):
        if connection.vendor == "postgresql":
            self.skipTest("This check only applies to non-PostgreSQL targets.")

        with self.assertRaises(CommandError):
            call_command(
                "migrate_sqlite_to_postgres",
                stdout=io.StringIO(),
            )


class TableOrderTests(SimpleTestCase):
    databases = {"default"}

    def test_parent_tables_come_before_children(self):
        ordered = _ordered_tables(
            {"library_gamefile", "games_game", "platforms_platform"}
        )

        self.assertLess(
            ordered.index("platforms_platform"),
            ordered.index("games_game"),
        )
        self.assertLess(
            ordered.index("games_game"),
            ordered.index("library_gamefile"),
        )


class PostgresMigrationIntegrationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires a PostgreSQL test database.")

    def test_migrates_sqlite_data_into_postgresql(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "db.sqlite3"
            data_dir = tmp_path / "data"
            cache_dir = tmp_path / "cache"
            env = os.environ.copy()
            env.update(
                {
                    "DJANGO_SECRET_KEY": (
                        "test-secret-key-0123456789abcdef0123456789"
                    ),
                    "PRESERVARR_DATABASE_URL": "",
                    "PRESERVARR_DB_PATH": str(source),
                    "PRESERVARR_DATA_DIR": str(data_dir),
                    "PRESERVARR_CACHE_DIR": str(cache_dir),
                }
            )
            subprocess.run(
                [
                    sys.executable,
                    "manage.py",
                    "migrate",
                    "--noinput",
                    "--verbosity",
                    "0",
                ],
                cwd=BASE_DIR,
                env=env,
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
            script = (
                "from django.contrib.auth import get_user_model\n"
                "from django.contrib.auth.models import Group, Permission\n"
                "from apps.core.models import AppSetting, ApiKey\n"
                "from apps.dats.models import DatFile, DatGame, DatMachine\n"
                "from apps.games.models import Game\n"
                "from apps.history.models import HistoryEvent\n"
                "from apps.library.models import GameFile, RootFolder\n"
                "from apps.platforms.models import Platform\n"
                "AppSetting.objects.update_or_create(pk=1, defaults={\n"
                "  'instance_name': 'Migrated SQLite',\n"
                "  'one_game_one_rom_regions': ['eu', 'us'],\n"
                "})\n"
                "user = get_user_model().objects.create_user(\n"
                "  username='sqlite-migrated', password='secret-password'\n"
                ")\n"
                "group = Group.objects.create(name='Migrated Group')\n"
                "group.permissions.add(Permission.objects.first())\n"
                "user.groups.add(group)\n"
                "ApiKey.objects.create(\n"
                "  name='sqlite-key', key='k' * 64, user=user\n"
                ")\n"
                "platform = Platform.objects.create(\n"
                "  name='Migration Test Console',\n"
                "  slug='migration-test-console',\n"
                "  extensions='.bin',\n"
                "  chd_codecs=['lzma', 'zlib'],\n"
                ")\n"
                "game = Game.objects.create(\n"
                "  title='Migration Test Game',\n"
                "  platform=platform,\n"
                "  status='owned',\n"
                "  monitored=True,\n"
                "  developer='Migration Dev',\n"
                ")\n"
                "root = RootFolder.objects.create(\n"
                "  path='/data/library/migration-test', platform=platform\n"
                ")\n"
                "GameFile.objects.create(\n"
                "  root=root, game=game,\n"
                "  relative_path='Migration Test Game.bin',\n"
                "  file_name='Migration Test Game.bin',\n"
                "  extension='bin', size_bytes=12345,\n"
                "  crc32='deadbeef', validation='valid', is_primary=True,\n"
                ")\n"
                "dat = DatFile.objects.create(\n"
                "  platform=platform, name='Migration Test DAT',\n"
                "  is_primary=True, entry_count=1,\n"
                ")\n"
                "machine = DatMachine.objects.create(\n"
                "  dat=dat, name='migration-machine',\n"
                "  device_refs=['device-a'], samples=['sample-a'],\n"
                ")\n"
                "DatGame.objects.create(\n"
                "  dat=dat, machine=machine, name='Migration Test Game',\n"
                "  rom_name='game.bin', size=12345, crc='deadbeef',\n"
                ")\n"
                "HistoryEvent.objects.create(\n"
                "  event_type='imported', user=user, game=game,\n"
                "  message='Imported from SQLite', data={'ok': True},\n"
                ")\n"
            )
            seed_result = subprocess.run(
                [sys.executable, "manage.py", "shell", "-c", script],
                cwd=BASE_DIR,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(
                seed_result.returncode,
                0,
                seed_result.stderr or seed_result.stdout,
            )

            out = io.StringIO()
            call_command(
                "migrate_sqlite_to_postgres",
                source=str(source),
                skip_migrate=True,
                force=True,
                stdout=out,
            )

            from django.contrib.auth import get_user_model

            from apps.core.models import ApiKey, AppSetting, SearchDocument
            from apps.core.search import search_object_ids
            from apps.dats.models import DatFile, DatGame
            from apps.games.models import Game
            from apps.history.models import HistoryEvent
            from apps.library.models import GameFile, RootFolder
            from apps.platforms.models import Platform

            setting = AppSetting.objects.get(pk=1)
            self.assertEqual(setting.instance_name, "Migrated SQLite")
            self.assertEqual(setting.one_game_one_rom_regions, ["eu", "us"])
            user = get_user_model().objects.get(username="sqlite-migrated")
            self.assertTrue(user.check_password("secret-password"))
            self.assertEqual(
                list(user.groups.values_list("name", flat=True)),
                ["Migrated Group"],
            )
            self.assertTrue(
                ApiKey.objects.filter(name="sqlite-key", user=user).exists()
            )
            platform = Platform.objects.get(name="Migration Test Console")
            self.assertEqual(platform.chd_codecs, ["lzma", "zlib"])
            game = Game.objects.get(title="Migration Test Game")
            self.assertEqual(game.platform_id, platform.pk)
            self.assertEqual(game.developer, "Migration Dev")
            game_file = GameFile.objects.get(game=game)
            self.assertEqual(game_file.root.path, "/data/library/migration-test")
            self.assertEqual(
                RootFolder.objects.get(pk=game_file.root_id).platform_id,
                platform.pk,
            )
            dat = DatFile.objects.get(name="Migration Test DAT")
            self.assertEqual(dat.entry_count, 1)
            machine = dat.machines.get()
            self.assertEqual(
                machine.device_refs, ["device-a"]
            )
            self.assertEqual(machine.samples, ["sample-a"])
            self.assertEqual(DatGame.objects.get(dat=dat).crc, "deadbeef")
            self.assertTrue(
                HistoryEvent.objects.filter(
                    game=game, data={"ok": True}
                ).exists()
            )
            self.assertTrue(
                SearchDocument.objects.filter(
                    kind="game", object_id=game.pk
                ).exists()
            )
            self.assertTrue(
                SearchDocument.objects.filter(
                    kind="file", object_id=game_file.pk
                ).exists()
            )
            self.assertIn(
                game.pk, search_object_ids("game", "Migration Test Game")
            )

            source_db = sqlite3.connect(source)
            self.addCleanup(source_db.close)
            target_tables = sorted(
                set(connection.introspection.table_names())
                - {"django_migrations", "core_searchdocument"}
            )
            for table in target_tables:
                source_count = source_db.execute(
                    f'SELECT COUNT(*) FROM "{table}"'
                ).fetchone()[0]
                with connection.cursor() as cursor:
                    cursor.execute(f'SELECT COUNT(*) FROM "{table}"')
                    target_count = cursor.fetchone()[0]
                self.assertEqual(
                    target_count,
                    source_count,
                    f"Row count mismatch in {table}",
                )

            new_platform = Platform.objects.create(
                name="Created After Migration",
                slug="created-after-migration",
            )
            self.assertGreater(new_platform.pk, platform.pk)
            self.assertIn("Migrated", out.getvalue())
