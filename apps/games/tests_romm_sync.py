import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.core.models import AppSetting, BackgroundJob
from apps.games.models import Game, GameRommLink
from apps.games.romm_sync import sync_platform, sync_romm
from apps.library.models import GameFile
from apps.library.services import platform_library_path
from apps.platforms.models import Platform


def _romm_rom(platform, title="Super Mario World"):
    file_name = f"{title} (USA).sfc"
    return {
        "id": 42,
        "igdb_id": 1234,
        "ss_id": 5678,
        "moby_id": 9012,
        "tgdb_id": 3456,
        "launchbox_id": 7890,
        "ra_id": 2468,
        "hasheous_id": 1357,
        "flashpoint_id": "fp-42",
        "name": title,
        "fs_name_no_ext": f"{title} (USA)",
        "summary": "Mario explores Dinosaur Land.",
        "regions": ["USA"],
        "platform_fs_slug": platform.folder_name,
        "files": [
            {
                "file_name": file_name,
                "file_path": platform.folder_name,
                "full_path": f"{platform.folder_name}/{file_name}",
                "file_size_bytes": 12,
                "crc_hash": "AABBCCDD",
                "md5_hash": "",
                "sha1_hash": "",
                "category": "game",
                "missing_from_fs": False,
            }
        ],
        "metadatum": {
            "genres": ["Platform"],
            "companies": ["Nintendo"],
            "developers": ["Nintendo EAD"],
            "publishers": ["Nintendo"],
            "first_release_date": 662688000000,
        },
    }


class RommSyncTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.override = override_settings(
            DATA_DIR=str(self.base),
            PRESERVARR_LIBRARY_PATH=str(self.base / "library"),
        )
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.platform = Platform.objects.create(
            name="RomM SNES",
            extensions=".sfc",
            folder_name="snes",
            managed=True,
        )
        settings_obj = AppSetting.get_solo()
        settings_obj.romm_url = "http://romm:8080"
        settings_obj.romm_api_key = "key"
        settings_obj.save(
            update_fields=["romm_url", "romm_api_key"]
        )

    def _write_local_file(self, rom):
        item = rom["files"][0]
        path = platform_library_path(self.platform) / Path(
            item["full_path"]
        ).relative_to(self.platform.folder_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"rom-data")
        return path

    def test_sync_creates_a_game_and_links_its_local_file(self):
        rom = _romm_rom(self.platform)
        local = self._write_local_file(rom)

        with patch(
            "apps.games.romm_sync._fetch_romm_roms",
            return_value=[rom],
        ):
            result = sync_platform(self.platform)

        self.assertEqual(result["created"], 1)
        self.assertEqual(result["files_linked"], 1)
        game = Game.objects.get(platform=self.platform)
        self.assertEqual(game.romm_id, 42)
        self.assertEqual(game.igdb_id, 1234)
        self.assertEqual(game.screenscraper_id, 5678)
        self.assertEqual(game.mobygames_id, 9012)
        self.assertEqual(game.thegamesdb_id, 3456)
        self.assertEqual(game.launchbox_id, 7890)
        self.assertEqual(game.retroachievements_id, 2468)
        self.assertEqual(game.hasheous_id, 1357)
        self.assertEqual(game.flashpoint_id, "fp-42")
        self.assertEqual(game.status, Game.Status.OWNED)
        self.assertEqual(game.description, "Mario explores Dinosaur Land.")
        game_file = GameFile.objects.get(game=game)
        self.assertEqual(game_file.size_bytes, 12)
        self.assertEqual(game_file.crc32, "aabbccdd")
        self.assertTrue(local.exists())
        link = GameRommLink.objects.get(romm_id=42)
        self.assertEqual(link.game, game)
        self.assertEqual(link.provider_ids["igdb_id"], 1234)
        self.assertEqual(link.provider_ids["screenscraper_id"], 5678)

    def test_sibling_romm_versions_share_one_game(self):
        first = _romm_rom(self.platform)
        second = _romm_rom(self.platform)
        second.update(
            {
                "id": 43,
                "regions": ["Europe"],
                "igdb_id": 9999,
            }
        )
        second["files"] = []

        with patch(
            "apps.games.romm_sync._fetch_romm_roms",
            return_value=[first, second],
        ):
            result = sync_platform(self.platform)

        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 1)
        self.assertEqual(GameRommLink.objects.count(), 2)
        game = Game.objects.get(platform=self.platform)
        self.assertEqual(game.romm_id, 42)
        self.assertEqual(
            set(
                GameRommLink.objects.values_list("romm_id", flat=True)
            ),
            {42, 43},
        )
        self.assertEqual(result["links_created"], 2)

    def test_dry_run_does_not_create_games_or_files(self):
        rom = _romm_rom(self.platform)
        self._write_local_file(rom)

        with patch(
            "apps.games.romm_sync._fetch_romm_roms",
            return_value=[rom],
        ):
            result = sync_platform(
                self.platform,
                options={"dry_run": True},
            )

        self.assertEqual(result["created"], 1)
        self.assertEqual(result["files_found"], 1)
        self.assertFalse(Game.objects.filter(platform=self.platform).exists())
        self.assertFalse(GameFile.objects.exists())

    def test_options_can_skip_game_creation(self):
        rom = _romm_rom(self.platform)
        self._write_local_file(rom)

        with patch(
            "apps.games.romm_sync._fetch_romm_roms",
            return_value=[rom],
        ):
            result = sync_platform(
                self.platform,
                options={"import_games": False},
            )

        self.assertEqual(result["created"], 0)
        self.assertFalse(Game.objects.filter(platform=self.platform).exists())

    def test_sync_uses_crc_fallback_when_the_path_changed(self):
        rom = _romm_rom(self.platform)
        rom["files"][0]["full_path"] = "snes/old/path/renamed.sfc"
        rom["files"][0]["file_name"] = "renamed.sfc"
        root_path = platform_library_path(self.platform)
        root_path.mkdir(parents=True, exist_ok=True)
        local = root_path / "new" / "renamed.sfc"
        local.parent.mkdir()
        local.write_bytes(b"rom-data")
        from apps.library.models import RootFolder

        root_folder = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        GameFile.objects.create(
            root=root_folder,
            relative_path="new/renamed.sfc",
            file_name="renamed.sfc",
            crc32="aabbccdd",
        )

        with patch(
            "apps.games.romm_sync._fetch_romm_roms",
            return_value=[rom],
        ):
            result = sync_platform(self.platform)

        self.assertEqual(result["files_linked"], 1)
        game_file = GameFile.objects.get(
            root=root_folder, relative_path="new/renamed.sfc"
        )
        self.assertEqual(game_file.game.title, "Super Mario World")

    def test_sync_reuses_an_existing_game(self):
        game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        rom = _romm_rom(self.platform)
        self._write_local_file(rom)

        with patch(
            "apps.games.romm_sync._fetch_romm_roms",
            return_value=[rom],
        ):
            result = sync_platform(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 1)
        game.refresh_from_db()
        self.assertEqual(game.romm_id, 42)
        self.assertEqual(game.publisher, "Nintendo")

    def test_sync_reports_missing_romm_configuration(self):
        settings_obj = AppSetting.get_solo()
        settings_obj.romm_url = ""
        settings_obj.romm_api_key = ""
        settings_obj.save(update_fields=["romm_url", "romm_api_key"])

        result = sync_romm([self.platform])

        self.assertEqual(result["error"], "not_configured")

    @patch("apps.games.romm_sync.sync_platform")
    @patch("apps.games.romm_sync.romm_platform_id", return_value="1")
    def test_sync_romm_checkpoints_each_platform(self, platform_id, sync):
        sync.return_value = {
            "roms": 2,
            "created": 1,
            "updated": 1,
            "files_linked": 1,
            "skipped": 0,
            "error": None,
        }
        seen = []

        result = sync_romm(
            [self.platform],
            on_platform=lambda platform, value: seen.append(platform.pk),
        )

        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["created"], 1)
        self.assertEqual(seen, [self.platform.pk])

    @patch("apps.games.romm_sync.sync_romm")
    def test_worker_records_the_result(self, sync):
        from apps.core.tasks import _run_romm_sync

        def fake_sync(platforms, **kwargs):
            callback = kwargs.get("on_platform")
            for platform in platforms:
                if callback is not None:
                    callback(
                        platform,
                        {
                            "roms": 1,
                            "created": 1,
                            "updated": 0,
                            "files_linked": 1,
                            "skipped": 0,
                            "error": None,
                        },
                    )
            return {
                "platforms": len(platforms),
                "matched": len(platforms),
                "roms": len(platforms),
                "created": len(platforms),
                "updated": 0,
                "files_linked": len(platforms),
                "skipped": 0,
                "error": None,
                "errors": [],
            }

        sync.side_effect = fake_sync
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.ROMM_SYNC,
            status=BackgroundJob.Status.RUNNING,
        )

        _run_romm_sync(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.data["counts"]["created"], 1)
        self.assertIn("1 files linked", job.message)
