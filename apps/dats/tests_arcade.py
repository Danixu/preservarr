import tempfile
from pathlib import Path

from django.test import TestCase, override_settings

from apps.dats.arcade_migration import (
    is_legacy_libretro_catalogue,
    plan_arcade_migration,
)
from apps.dats.game_sync import sync_games_from_dat
from apps.dats.index import DatIndex
from apps.dats.mame_catalogue import arcade_dependency_context
from apps.dats.mame_source import is_mame_platform
from apps.dats.models import DatFile, DatGame
from apps.dats.parsers import parse_dat
from apps.dats.sync import import_dat_file
from apps.games.models import Game
from apps.games.regions import (
    apply_game_filters,
    catalogue_games,
    filtered_game_ids,
)
from apps.library.matching import GameIndex, TargetedGameMatcher, build_game_index
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform

ARCADE_LISTXML = """<?xml version="1.0"?>
<mame build="0.289">
  <machine name="neogeo" sourcefile="neogeo.cpp" isbios="yes" runnable="no">
    <description>Neo-Geo</description>
    <year>1990</year>
    <manufacturer>SNK</manufacturer>
    <rom name="sp-s2.sp1" size="131072" crc="9036d879" region="mainbios"/>
  </machine>
  <machine name="z80" sourcefile="cpu/z80.cpp" isdevice="yes" runnable="no">
    <description>Zilog Z80</description>
    <rom name="z80.bin" size="2" crc="22222222" region="cpu"/>
  </machine>
  <machine name="puckman" sourcefile="pacman/pacman.cpp" romof="neogeo" runnable="yes">
    <description>PuckMan (Japan set 1)</description>
    <year>1980</year>
    <manufacturer>Namco</manufacturer>
    <rom name="pm1_prg1.6e" size="4" crc="AAAA1111" region="maincpu"/>
  </machine>
  <machine name="pacman" sourcefile="pacman/pacman.cpp" cloneof="puckman" romof="neogeo" runnable="yes">
    <description>Pac-Man (Midway)</description>
    <year>1980</year>
    <manufacturer>Namco (Midway license)</manufacturer>
    <device_ref name="z80"/>
    <rom name="pacman.6e" size="4" crc="BBBB2222" region="maincpu"/>
    <rom name="sp-s2.sp1" merge="sp-s2.sp1" size="131072" crc="9036d879" region="mainbios" optional="yes"/>
    <rom name="201-s1.bin" size="4" crc="33333333" status="nodump"/>
    <rom name="bad.bin" size="4" crc="44444444" status="baddump"/>
  </machine>
  <machine name="galaga" sourcefile="namco/galaga.cpp" runnable="yes">
    <description>Galaga (Namco rev. B)</description>
    <year>1981</year>
    <manufacturer>Namco</manufacturer>
    <rom name="gg1.bin" size="4" crc="CCCC3333" region="maincpu"/>
  </machine>
</mame>
"""


class ArcadeCatalogueTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.set_layout = "non-merged"
        self.platform.save(
            update_fields=["managed", "mame_version", "set_layout"]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()

    def _import(self):
        path = Path(self.tmp.name) / "mame-0289.xml"
        path.write_text(ARCADE_LISTXML, encoding="utf-8")
        return import_dat_file(
            self.platform, path, source=DatFile.Source.MAME
        )

    def test_catalogue_uses_short_name_and_description_without_bios_devices(self):
        self._import()

        games = {
            game.short_name: game
            for game in Game.objects.filter(platform=self.platform)
        }
        self.assertEqual(set(games), {"puckman", "pacman", "galaga"})
        self.assertNotIn("neogeo", games)
        self.assertNotIn("z80", games)
        pacman = games["pacman"]
        self.assertEqual(pacman.title, "Pac-Man (Midway)")
        self.assertEqual(pacman.release_year, 1980)
        self.assertEqual(pacman.developer, "Namco (Midway license)")
        self.assertEqual(pacman.variant_group, "")
        # The clone is its own catalogue row, not merged into the parent.
        self.assertIn("puckman", games)
        self.assertEqual(games["puckman"].title, "PuckMan (Japan set 1)")

        # Re-sync is idempotent.
        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 3
        )

    def test_deleted_arcade_game_is_not_recreated(self):
        from apps.games.exclusions import exclude_games

        self._import()
        pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )
        exclude_games([pacman])
        pacman.delete()

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform, short_name="pacman"
            ).exists()
        )
        self.assertEqual(
            set(
                Game.objects.filter(platform=self.platform).values_list(
                    "short_name", flat=True
                )
            ),
            {"puckman", "galaga"},
        )

    def test_arcade_ignores_1g1r_and_version_grouping(self):
        from apps.core.models import AppSetting

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = ["usa"]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        self.platform.group_variants = True
        self.platform.group_game_versions = True
        self.platform.use_global_one_game_one_rom = True
        self.platform.save(
            update_fields=[
                "group_variants",
                "group_game_versions",
                "use_global_one_game_one_rom",
            ]
        )
        self._import()

        self.assertTrue(is_mame_platform(self.platform))
        self.assertIsNone(filtered_game_ids(self.platform))
        self.assertEqual(apply_game_filters(self.platform), 0)
        self.assertEqual(
            catalogue_games(self.platform).count(), 3
        )
        self.assertEqual(
            set(
                Game.objects.filter(platform=self.platform).values_list(
                    "short_name", flat=True
                )
            ),
            {"puckman", "pacman", "galaga"},
        )

    def test_arcade_matching_and_dat_entries_use_short_name(self):
        self._import()
        pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )
        index = build_game_index(self.platform)
        self.assertIsInstance(index, GameIndex)
        self.assertEqual(index.match_dat_entry("pacman").pk, pacman.pk)
        self.assertEqual(index.match_loose_title("pacman").pk, pacman.pk)
        matcher = TargetedGameMatcher(self.platform)
        self.assertEqual(matcher.match_dat_entry("pacman").pk, pacman.pk)
        self.assertEqual(matcher.match_loose_title("pacman").pk, pacman.pk)

        dat_index = DatIndex.for_platform(self.platform)
        entries = dat_index.entries_for_game(
            pacman.title, short_name=pacman.short_name
        )
        self.assertEqual(
            {entry.rom_name for entry in entries},
            {"pacman.6e", "sp-s2.sp1", "201-s1.bin", "bad.bin"},
        )
        entry = dat_index.match_file(
            crc="BBBB2222",
            source_name="pacman.6e",
            game_title=pacman.title,
            short_name=pacman.short_name,
        )
        self.assertEqual(entry.rom_name, "pacman.6e")

    def test_ambiguous_preexisting_game_is_not_reused_by_file_stem(self):
        self._import()
        Game.objects.filter(platform=self.platform).delete()
        root_path = Path(self.tmp.name) / "library"
        root_path.mkdir(parents=True, exist_ok=True)
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        ambiguous = Game.objects.create(
            title="Ambiguous Old Game",
            platform=self.platform,
            developer="Do Not Inherit",
            status=Game.Status.OWNED,
        )
        files = []
        for stem in ("pacman", "puckman"):
            path = root_path / f"{stem}.zip"
            path.write_bytes(b"set")
            files.append(
                GameFile.objects.create(
                    root=root,
                    game=ambiguous,
                    relative_path=path.name,
                    file_name=path.name,
                    extension=".zip",
                    size_bytes=3,
                    crc32="AAAAAAAA",
                )
            )

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 3)
        self.assertFalse(Game.objects.filter(pk=ambiguous.pk).exists())
        games = {
            game.short_name: game
            for game in Game.objects.filter(platform=self.platform)
        }
        self.assertEqual(set(games), {"puckman", "pacman", "galaga"})
        self.assertEqual(games["pacman"].developer, "Namco (Midway license)")
        self.assertEqual(games["puckman"].developer, "Namco")
        for game_file in files:
            game_file.refresh_from_db()
            self.assertTrue((root_path / game_file.relative_path).exists())
            self.assertIn(
                game_file.game.short_name,
                {game_file.relative_path.removesuffix(".zip")},
            )

    def test_sync_prunes_stale_games_and_relinks_unmatched_files(self):
        self._import()
        root = RootFolder.objects.create(
            path=str(Path(self.tmp.name) / "library"),
            platform=self.platform,
        )
        Path(root.path).mkdir(parents=True, exist_ok=True)
        stale = Game.objects.create(
            title="Old Removed Set",
            short_name="removedset",
            platform=self.platform,
            status=Game.Status.OWNED,
        )
        stale_path = Path(root.path) / "removedset.zip"
        stale_path.write_bytes(b"stale-set")
        stale_file = GameFile.objects.create(
            root=root,
            game=stale,
            relative_path="removedset.zip",
            file_name="removedset.zip",
            extension=".zip",
            size_bytes=10,
            crc32="DEADBEEF",
        )
        orphan_path = Path(root.path) / "galaga.zip"
        orphan_path.write_bytes(b"galaga-set")
        orphan_file = GameFile.objects.create(
            root=root,
            game=None,
            relative_path="galaga.zip",
            file_name="galaga.zip",
            extension=".zip",
            size_bytes=10,
            crc32="CAFEBABE",
        )

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["removed"], 1)
        self.assertFalse(Game.objects.filter(pk=stale.pk).exists())
        stale_file.refresh_from_db()
        self.assertIsNone(stale_file.game_id)
        self.assertTrue(stale_path.exists())

        galaga = Game.objects.get(
            platform=self.platform, short_name="galaga"
        )
        orphan_file.refresh_from_db()
        self.assertEqual(orphan_file.game_id, galaga.pk)
        galaga.refresh_from_db()
        self.assertEqual(galaga.status, Game.Status.OWNED)

    def test_dependency_context_exposes_bios_device_and_known_states(self):
        self._import()
        pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )
        context = arcade_dependency_context(pacman)
        self.assertEqual(context["short_name"], "pacman")
        self.assertEqual(context["zip_name"], "pacman.zip")
        self.assertEqual(context["mame_version"], "0.289")
        self.assertEqual(context["required_count"], 3)
        self.assertEqual(context["optional_count"], 1)
        self.assertEqual(context["nodump_count"], 1)
        self.assertFalse(context["unknown_machine"])
        deps = {dep["short_name"]: dep for dep in context["dependencies"]}
        self.assertEqual(deps["neogeo"]["kind"], "bios")
        self.assertTrue(deps["neogeo"]["is_bios"])
        self.assertIsNone(deps["neogeo"]["game_id"])
        self.assertEqual(deps["z80"]["kind"], "device")
        self.assertTrue(deps["z80"]["is_device"])
        self.assertEqual(deps["puckman"]["kind"], "parent")
        puckman = Game.objects.get(
            platform=self.platform, short_name="puckman"
        )
        self.assertEqual(deps["puckman"]["game_id"], puckman.pk)

        states = {item["name"]: item["state"] for item in context["known_states"]}
        self.assertEqual(states["201-s1.bin"], "nodump")
        self.assertEqual(states["bad.bin"], "baddump")
        self.assertEqual(states["sp-s2.sp1"], "optional")


class ArcadeVersionRegressionTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.289"
        self.platform.set_layout = "non-merged"
        self.platform.save(
            update_fields=["managed", "mame_version", "set_layout"]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()

    def test_mame_version_change_keeps_library_files_on_disk(self):
        from apps.dats.mame_source import store_mame_dat_in_cache
        from apps.dats.sync import apply_mame_version

        old_path = Path(self.tmp.name) / "mame-0289.xml"
        old_path.write_text(ARCADE_LISTXML, encoding="utf-8")
        import_dat_file(
            self.platform, old_path, source=DatFile.Source.MAME
        )
        pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )
        root_path = Path(self.tmp.name) / "library" / "arcade"
        root_path.mkdir(parents=True)
        root = RootFolder.objects.create(
            path=str(root_path), platform=self.platform
        )
        archive = root_path / "pacman.zip"
        archive.write_bytes(b"pacman-library-data")
        game_file = GameFile.objects.create(
            root=root,
            game=pacman,
            relative_path="pacman.zip",
            file_name="pacman.zip",
            extension=".zip",
            size_bytes=archive.stat().st_size,
            crc32="BBBB2222",
        )
        new_xml = """<?xml version="1.0"?>
<mame build="0.290">
  <machine name="galaga" runnable="yes">
    <description>Galaga (Namco rev. B)</description>
    <year>1981</year>
    <manufacturer>Namco</manufacturer>
    <rom name="gg1.bin" size="4" crc="CCCC3333" region="maincpu"/>
  </machine>
</mame>
"""
        new_path = Path(self.tmp.name) / "mame-0290.xml"
        new_path.write_text(new_xml, encoding="utf-8")
        store_mame_dat_in_cache("0.290", new_path)

        applied = apply_mame_version(
            self.platform, "0.290", "non-merged"
        )

        self.assertEqual(applied["version"], "0.290")
        self.assertTrue(archive.exists())
        self.assertEqual(archive.read_bytes(), b"pacman-library-data")
        game_file.refresh_from_db()
        self.assertIsNone(game_file.game_id)
        self.assertTrue(GameFile.objects.filter(pk=game_file.pk).exists())
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform, short_name="pacman"
            ).exists()
        )
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform, short_name="galaga"
            ).exists()
        )


class ArcadeMigrationTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_version = "0.288"
        self.platform.mame_dat_source = "progetto-snaps"
        self.platform.set_layout = "non-merged"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_version",
                "mame_dat_source",
                "set_layout",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()
        self.root_path = Path(self.tmp.name) / "library"
        self.root_path.mkdir(parents=True)
        self.root = RootFolder.objects.create(
            path=str(self.root_path), platform=self.platform
        )
        self._seed_legacy()

    def _seed_legacy(self):
        self.legacy = DatFile.objects.create(
            platform=self.platform,
            is_primary=True,
            source=DatFile.Source.LIBRETRO,
            name="MAME - Consolidated ROM Sets",
            version="2017-02-14",
            entry_count=5,
        )
        entries = [
            ("Pac-Man (World)", "pacman.zip", "C1C1C1C1"),
            ("PuckMan (Japan)", "puckman.zip", "C2C2C2C2"),
            ("Unknown Game (World)", "unknown.zip", "C3C3C3C3"),
            ("Same Game (USA)", "pacman.zip", "C4C4C4C4"),
            ("Same Game (Japan)", "puckman.zip", "C5C5C5C5"),
        ]
        for name, rom_name, crc in entries:
            DatGame.objects.create(
                dat=self.legacy,
                name=name,
                rom_name=rom_name,
                crc=crc,
            )
        self.pacman_old = Game.objects.create(
            title="Pac-Man",
            platform=self.platform,
            status=Game.Status.OWNED,
            developer="Original Metadata",
        )
        self.puckman_old = Game.objects.create(
            title="PuckMan",
            platform=self.platform,
            status=Game.Status.OWNED,
        )
        self.unknown_old = Game.objects.create(
            title="Unknown Game",
            platform=self.platform,
            status=Game.Status.OWNED,
        )
        self.ambiguous_old = Game.objects.create(
            title="Same Game",
            platform=self.platform,
        )
        self.pacman_path = self.root_path / "Pac-Man (World).zip"
        self.pacman_path.write_bytes(b"pacman-zip-data")
        self.pacman_file = GameFile.objects.create(
            root=self.root,
            game=self.pacman_old,
            relative_path=self.pacman_path.name,
            file_name="pacman.zip",
            extension=".zip",
            size_bytes=len(b"pacman-zip-data"),
            crc32="C1C1C1C1",
        )
        self.puckman_path = self.root_path / "PuckMan (Japan).zip"
        self.puckman_path.write_bytes(b"puckman-zip-data")
        self.puckman_file = GameFile.objects.create(
            root=self.root,
            game=self.puckman_old,
            relative_path=self.puckman_path.name,
            file_name="puckman.zip",
            extension=".zip",
            size_bytes=len(b"puckman-zip-data"),
            crc32="C2C2C2C2",
        )
        self.unknown_path = self.root_path / "unknown.zip"
        self.unknown_path.write_bytes(b"unknown-zip-data")
        self.unknown_file = GameFile.objects.create(
            root=self.root,
            game=self.unknown_old,
            relative_path=self.unknown_path.name,
            file_name="unknown.zip",
            extension=".zip",
            size_bytes=len(b"unknown-zip-data"),
            crc32="C3C3C3C3",
        )

    def test_legacy_detection_and_preview_are_non_destructive(self):
        self.assertTrue(is_legacy_libretro_catalogue(self.platform))
        parsed = parse_dat(ARCADE_LISTXML)
        preview = plan_arcade_migration(self.platform, parsed=parsed)

        self.assertTrue(preview["legacy"])
        matched = {
            item["short_name"]: item for item in preview["matched"]
        }
        self.assertEqual(set(matched), {"pacman", "puckman"})
        self.assertEqual(matched["pacman"]["game_id"], self.pacman_old.pk)
        self.assertEqual(matched["pacman"]["reason"], "zip_name")
        self.assertEqual(preview["counts"]["matched_games"], 2)
        self.assertEqual(preview["counts"]["ambiguous_games"], 1)
        self.assertEqual(
            preview["ambiguous_games"][0]["title"], "Same Game"
        )
        self.assertIn(
            "Unknown Game",
            {item["title"] for item in preview["unmatched_games"]},
        )
        # Preview changed nothing.
        self.pacman_old.refresh_from_db()
        self.assertEqual(self.pacman_old.title, "Pac-Man")
        self.assertEqual(self.pacman_old.short_name, "")
        self.assertEqual(
            DatGame.objects.filter(dat=self.legacy).count(), 5
        )

    def test_import_migrates_unambiguous_games_and_keeps_unmatched_files(self):
        target = Path(self.tmp.name) / "mame-0289.xml"
        target.write_text(ARCADE_LISTXML, encoding="utf-8")

        import_dat_file(self.platform, target, source=DatFile.Source.MAME)

        self.pacman_old.refresh_from_db()
        self.assertEqual(self.pacman_old.short_name, "pacman")
        self.assertEqual(self.pacman_old.title, "Pac-Man (Midway)")
        self.assertEqual(self.pacman_old.status, Game.Status.OWNED)
        self.assertEqual(self.pacman_old.developer, "Original Metadata")
        self.assertEqual(self.pacman_old.release_year, 1980)
        self.pacman_file.refresh_from_db()
        self.assertEqual(self.pacman_file.game_id, self.pacman_old.pk)
        self.assertTrue(self.pacman_path.exists())

        self.puckman_old.refresh_from_db()
        self.assertEqual(self.puckman_old.short_name, "puckman")
        self.assertEqual(self.puckman_old.title, "PuckMan (Japan set 1)")
        self.puckman_file.refresh_from_db()
        self.assertEqual(self.puckman_file.game_id, self.puckman_old.pk)

        # New machines were added; unmatched old games were removed from the
        # catalogue, but their files stay indexed and on disk.
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform,
                short_name="galaga",
                title="Galaga (Namco rev. B)",
            ).exists()
        )
        self.assertFalse(
            Game.objects.filter(pk=self.unknown_old.pk).exists()
        )
        self.assertFalse(
            Game.objects.filter(pk=self.ambiguous_old.pk).exists()
        )
        self.unknown_file.refresh_from_db()
        self.assertIsNone(self.unknown_file.game_id)
        self.assertTrue(self.unknown_path.exists())
        self.assertEqual(
            set(
                Game.objects.filter(platform=self.platform).values_list(
                    "short_name", flat=True
                )
            ),
            {"pacman", "puckman", "galaga"},
        )

    def test_preview_mame_update_and_ui_show_migration_preview(self):
        from django.contrib.auth import get_user_model
        from django.test import Client
        from django.urls import reverse

        from apps.dats.mame_source import store_mame_dat_in_cache
        from apps.dats.sync import preview_mame_update

        target = Path(self.tmp.name) / "mame-0289-cache.xml"
        target.write_text(ARCADE_LISTXML, encoding="utf-8")
        store_mame_dat_in_cache("0.289", target)
        preview = preview_mame_update(
            self.platform, "0.289", "non-merged"
        )
        migration = preview["migration"]
        self.assertIsNotNone(migration)
        self.assertTrue(migration["legacy"])
        self.assertEqual(migration["counts"]["matched_games"], 2)

        user = get_user_model().objects.create_user(
            username="arcade-preview", password="secret"
        )
        client = Client()
        client.force_login(user)
        detail = client.get(
            reverse("platforms:detail", args=[self.platform.pk])
        )
        self.assertContains(detail, "Legacy Libretro catalogue")
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_mame_update

        response = client.get(
            reverse("platforms:mame_preview", args=[self.platform.pk]),
            {"version": "0.289", "set_layout": "non-merged"},
        )
        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.MAME_UPDATE
        )
        status_url = reverse(
            "platforms:mame_preview_job",
            args=[self.platform.pk, job.pk],
        )
        self.assertRedirects(response, status_url)
        _run_mame_update(job.pk)
        response = client.get(status_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Legacy Libretro migration preview")
        self.assertContains(response, "Pac-Man")
        self.assertContains(response, "pacman.zip")

    def test_game_detail_shows_machine_dependencies_and_known_states(self):
        from django.contrib.auth import get_user_model
        from django.test import Client
        from django.urls import reverse

        target = Path(self.tmp.name) / "mame-0289.xml"
        target.write_text(ARCADE_LISTXML, encoding="utf-8")
        import_dat_file(self.platform, target, source=DatFile.Source.MAME)
        pacman = Game.objects.get(
            platform=self.platform, short_name="pacman"
        )
        user = get_user_model().objects.create_user(
            username="arcade-detail", password="secret"
        )
        client = Client()
        client.force_login(user)
        response = client.get(reverse("games:detail", args=[pacman.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pac-Man (Midway)")
        self.assertContains(response, "pacman")
        self.assertContains(response, "pacman.zip")
        self.assertContains(response, "Neo-Geo")
        self.assertContains(response, "Zilog Z80")
        self.assertContains(response, "nodump")
        self.assertContains(response, "baddump")
