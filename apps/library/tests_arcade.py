import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.games.models import Game
from apps.library.duplicates import apply_duplicate_plan, build_duplicate_plan
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


class ArcadeDuplicateTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root_path = Path(self.tmp.name) / "library" / "arcade"
        self.root_path.mkdir(parents=True)
        override = override_settings(
            DATA_DIR=self.tmp.name,
            PRESERVARR_LIBRARY_PATH=str(Path(self.tmp.name) / "library"),
        )
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.save(update_fields=["managed"])
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )

    def _game(self, short_name, title):
        return Game.objects.create(
            title=title,
            short_name=short_name,
            platform=self.platform,
            status=Game.Status.OWNED,
        )

    def _file(self, game, relative_path, file_name, data, crc):
        path = self.root_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return GameFile.objects.create(
            root=self.root,
            game=game,
            relative_path=relative_path,
            file_name=file_name,
            extension=Path(file_name).suffix.lower(),
            size_bytes=len(data),
            crc32=crc,
        )

    def test_clone_like_games_with_identical_content_are_never_duplicates(self):
        pacman = self._game("pacman", "Pac-Man (Midway)")
        puckman = self._game("puckman", "PuckMan (Japan set 1)")
        self._file(pacman, "pacman.zip", "pacman.zip", b"same", "AAAAAAAA")
        self._file(puckman, "puckman.zip", "puckman.zip", b"same", "AAAAAAAA")

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"], {"games": 0, "files": 0, "bytes": 0})
        self.assertEqual(plan["items"], [])

    def test_exact_copy_of_same_set_is_removed_and_keeper_stays(self):
        pacman = self._game("pacman", "Pac-Man (Midway)")
        keeper = self._file(
            pacman, "pacman.zip", "pacman.zip", b"pacman-data", "AAAAAAAA"
        )
        duplicate = self._file(
            pacman,
            "backup/pacman.zip",
            "pacman.zip",
            b"pacman-data",
            "AAAAAAAA",
        )
        other_game = self._game("puckman", "PuckMan (Japan set 1)")
        self._file(
            other_game, "puckman.zip", "puckman.zip", b"pacman-data", "AAAAAAAA"
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"]["games"], 1)
        self.assertEqual(plan["counts"]["files"], 1)
        self.assertEqual(plan["counts"]["bytes"], len(b"pacman-data"))
        item = plan["items"][0]
        self.assertEqual(item["title"], "Pac-Man (Midway)")
        self.assertEqual(item["files"][0]["id"], duplicate.pk)
        self.assertEqual(
            item["files"][0]["relative_path"], "backup/pacman.zip"
        )
        self.assertEqual(item["keeper"]["id"], keeper.pk)

        result = apply_duplicate_plan(self.platform)

        self.assertEqual(result["deleted_files"], 1)
        self.assertFalse((self.root_path / "backup/pacman.zip").exists())
        self.assertTrue((self.root_path / "pacman.zip").exists())
        self.assertTrue((self.root_path / "puckman.zip").exists())
        self.assertTrue(Game.objects.filter(pk=pacman.pk).exists())
        self.assertTrue(Game.objects.filter(pk=other_game.pk).exists())
        self.assertTrue(GameFile.objects.filter(pk=keeper.pk).exists())
        self.assertFalse(GameFile.objects.filter(pk=duplicate.pk).exists())

    def test_same_set_with_different_content_is_not_a_duplicate(self):
        galaga = self._game("galaga", "Galaga (Namco rev. B)")
        self._file(galaga, "galaga.zip", "galaga.zip", b"old-version", "11111111")
        self._file(
            galaga,
            "new/galaga.zip",
            "galaga.zip",
            b"new-version",
            "22222222",
        )

        plan = build_duplicate_plan(self.platform)

        self.assertEqual(plan["counts"], {"games": 0, "files": 0, "bytes": 0})
        self.assertEqual(plan["items"], [])

    def test_duplicate_preview_endpoint_supports_arcade(self):
        pacman = self._game("pacman", "Pac-Man (Midway)")
        self._file(pacman, "pacman.zip", "pacman.zip", b"x", "AAAAAAAA")
        self._file(
            pacman, "copy/pacman.zip", "pacman.zip", b"x", "AAAAAAAA"
        )
        from django.contrib.auth import get_user_model
        from django.test import Client

        user = get_user_model().objects.create_user(
            username="arcade-dup", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(
            reverse(
                "games:platform_duplicates_preview",
                args=[self.platform.pk],
            )
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["counts"]["games"], 1)
        self.assertEqual(data["counts"]["files"], 1)
