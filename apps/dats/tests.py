import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.dats.game_sync import sync_games_from_dat
from apps.dats.models import DatFile, DatGame, DatMachine
from apps.dats.parsers import (
    apply_variant_groups,
    normalize_clone_title,
    parse_clone_list,
    parse_dat,
)
from apps.dats.sources import (
    DatSource,
    extra_sources_for,
    source_for,
)
from apps.dats.sync import import_dat_file, sync_platform_dat
from apps.games.models import Game
from apps.games.titles import (
    clean_title,
    normalize_dat_title,
    normalize_regional_title,
    normalize_variant_title,
    version_rank,
)
from apps.library.matching import build_game_index
from apps.platforms.models import Platform

TEXT_DAT = """clrmamepro (
    name "Nintendo - Super Nintendo Entertainment System"
    description "Test DAT"
    version "2026.12.08"
    extensions "sfc"
)

game (
    name "Super Mario World (USA)"
    region "USA"
    rom ( name "Super Mario World (USA).sfc" size 524288 crc 5A9E3B79 md5 AABB sha1 CCDD )
)

game (
    name "Super Mario World (Japan)"
    cloneof "Super Mario World (USA)"
    region "Japan"
    rom ( name "Super Mario World (Japan).sfc" size 524288 crc 11223344 )
)

game (
    name "Chrono Trigger (USA)"
    region "USA"
    rom ( name "Chrono Trigger (USA).sfc" size 4194304 crc 2D206BF7 )
)
"""

XML_DAT = """<?xml version="1.0"?>
<datafile>
  <header>
    <name>Nintendo - Super Nintendo Entertainment System</name>
    <version>2026.12.08</version>
  </header>
  <game name="Super Mario World (USA)" region="USA">
    <description>Super Mario World (USA)</description>
    <rom name="Super Mario World (USA).sfc" size="524288" crc="5A9E3B79"/>
  </game>
  <game name="Super Mario World (Japan)" cloneof="Super Mario World (USA)">
    <rom name="Super Mario World (Japan).sfc" size="524288" crc="11223344"/>
  </game>
</datafile>
"""

CLONE_LIST = json.dumps(
    {
        "description": {"name": "Nintendo - Super Nintendo Entertainment System"},
        "variants": [
            {
                "group": "Super Mario World",
                "titles": [
                    {"searchTerm": "Super Mario World"},
                    {"searchTerm": "Super Mario World (Japan)"},
                ],
            }
        ],
    }
)


MAME_LISTXML = """<?xml version="1.0"?>
<mame build="0.289 (mame0289)" debug="no">
  <machine name="neogeo" sourcefile="neogeo.cpp" isbios="yes" runnable="no">
    <description>Neo-Geo</description>
    <year>1990</year>
    <manufacturer>SNK</manufacturer>
    <rom name="sp-s2.sp1" size="131072" crc="9036d879" sha1="1111111111111111111111111111111111111111" region="mainbios" offset="0"/>
  </machine>
  <machine name="mslug" sourcefile="neogeo.cpp" cloneof="neogeo" romof="neogeo" sampleof="neogeo">
    <description>Metal Slug - Super Vehicle-001</description>
    <year>1996</year>
    <manufacturer>Nazca</manufacturer>
    <device_ref name="z80"/>
    <device_ref name="ym2610"/>
    <rom name="201-p1.bin" size="1048576" crc="08c1033e" sha1="2222222222222222222222222222222222222222" region="maincpu" offset="0"/>
    <rom name="sp-s2.sp1" merge="sp-s2.sp1" size="131072" crc="9036d879" sha1="1111111111111111111111111111111111111111" region="mainbios" offset="0" optional="yes"/>
    <rom name="201-s1.bin" size="131072" crc="33333333" region="fixed" status="nodump"/>
    <disk name="mslug" sha1="4444444444444444444444444444444444444444" merge="mslug" region="ide" index="0" status="good"/>
  </machine>
</mame>
"""


MAME_TEXT_DAT = """mame (
    name "MAME"
    version "0.289"
)

game (
    name "pacman"
    description "Pac-Man (Midway)"
    year "1980"
    manufacturer "Namco (Midway license)"
    rom ( name "pacman.6e" size 4096 crc C1E6AB10 sha1 5555555555555555555555555555555555555555 region maincpu offset 0 )
)

game (
    name "puckman"
    description "PuckMan (Japan)"
    cloneof "pacman"
    romof "pacman"
    sampleof "pacman"
    rom ( name "puckman.6e" size 4096 crc AAAAAAAA region maincpu merge "pacman.6e" optional yes )
    disk ( name "puckman" sha1 BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB region ide )
)
"""


class MameParserMetadataTests(TestCase):
    def test_parse_mame_listxml_machine_and_file_metadata(self):
        parsed = parse_dat(MAME_LISTXML)

        self.assertTrue(parsed.is_mame)
        self.assertEqual(parsed.version, "0.289 (mame0289)")
        self.assertEqual(parsed.name, "MAME")
        self.assertEqual(
            [machine.name for machine in parsed.machines],
            ["neogeo", "mslug"],
        )
        bios, game = parsed.machines
        self.assertTrue(bios.is_bios)
        self.assertEqual(bios.description, "Neo-Geo")
        self.assertEqual(bios.year, "1990")
        self.assertEqual(bios.manufacturer, "SNK")
        self.assertFalse(bios.runnable)
        self.assertEqual((bios.cloneof, bios.romof, bios.sampleof), ("", "", ""))

        self.assertEqual(game.description, "Metal Slug - Super Vehicle-001")
        self.assertEqual(game.year, "1996")
        self.assertEqual(game.manufacturer, "Nazca")
        self.assertEqual(game.cloneof, "neogeo")
        self.assertEqual(game.romof, "neogeo")
        self.assertEqual(game.sampleof, "neogeo")
        self.assertEqual(game.device_refs, ["z80", "ym2610"])
        self.assertEqual(game.sourcefile, "neogeo.cpp")
        self.assertTrue(game.runnable)
        self.assertFalse(game.is_bios)
        self.assertFalse(game.is_device)

        entries = [
            entry for entry in parsed.entries if entry.name == "mslug"
        ]
        by_name = {entry.rom_name: entry for entry in entries}
        self.assertEqual(len(entries), 4)
        rom = by_name["201-p1.bin"]
        self.assertEqual(rom.name, "mslug")
        self.assertEqual(rom.description, game.description)
        self.assertEqual(rom.rom_region, "maincpu")
        self.assertFalse(rom.is_disk)
        self.assertFalse(rom.optional)
        self.assertEqual(rom.status, "")
        self.assertEqual(rom.crc, "08C1033E")
        self.assertEqual(rom.cloneof, "neogeo")

        declared_optional = by_name["sp-s2.sp1"]
        self.assertEqual(declared_optional.merge, "sp-s2.sp1")
        self.assertTrue(declared_optional.optional)
        self.assertEqual(declared_optional.rom_region, "mainbios")

        nodump = by_name["201-s1.bin"]
        self.assertEqual(nodump.status, "nodump")

        disk = by_name["mslug"]
        self.assertTrue(disk.is_disk)
        self.assertEqual(disk.merge, "mslug")
        self.assertEqual(disk.status, "good")
        self.assertEqual(disk.rom_region, "ide")
        self.assertEqual(disk.sha1, "4444444444444444444444444444444444444444")
        self.assertEqual(disk.crc, "")

    def test_parse_mame_text_dat_machine_and_file_metadata(self):
        parsed = parse_dat(MAME_TEXT_DAT)

        self.assertTrue(parsed.is_mame)
        self.assertEqual(parsed.version, "0.289")
        self.assertEqual(
            [machine.name for machine in parsed.machines],
            ["pacman", "puckman"],
        )
        pacman, puckman = parsed.machines
        self.assertEqual(pacman.description, "Pac-Man (Midway)")
        self.assertEqual(pacman.year, "1980")
        self.assertEqual(pacman.manufacturer, "Namco (Midway license)")
        self.assertEqual(puckman.cloneof, "pacman")
        self.assertEqual(puckman.romof, "pacman")
        self.assertEqual(puckman.sampleof, "pacman")

        rom = parsed.entries[0]
        self.assertEqual(rom.rom_region, "maincpu")
        self.assertEqual(rom.crc, "C1E6AB10")
        self.assertFalse(rom.is_disk)

        clone_rom = parsed.entries[1]
        self.assertEqual(clone_rom.merge, "pacman.6e")
        self.assertTrue(clone_rom.optional)
        self.assertEqual(clone_rom.rom_region, "maincpu")
        disk = parsed.entries[2]
        self.assertTrue(disk.is_disk)
        self.assertEqual(disk.name, "puckman")
        self.assertEqual(disk.rom_region, "ide")
        self.assertEqual(disk.sha1, "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB")

    def test_mame_import_persists_machine_and_file_metadata(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(DATA_DIR=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        platform = Platform.objects.get(slug="arcade")
        Game.objects.filter(platform=platform).delete()
        DatFile.objects.filter(platform=platform).delete()
        dat_path = Path(tmp.name) / "mame.xml"
        dat_path.write_text(MAME_LISTXML, encoding="utf-8")

        import_dat_file(
            platform, dat_path, source=DatFile.Source.MAME
        )

        dat_file = DatFile.objects.get(platform=platform, is_primary=True)
        self.assertEqual(dat_file.source, DatFile.Source.MAME)
        self.assertEqual(dat_file.version, "0.289 (mame0289)")
        machines = {
            machine.name: machine
            for machine in DatMachine.objects.filter(dat=dat_file)
        }
        self.assertEqual(set(machines), {"neogeo", "mslug"})
        mslug = machines["mslug"]
        self.assertTrue(mslug.is_bios is False)
        self.assertTrue(mslug.runnable)
        self.assertEqual(mslug.description, "Metal Slug - Super Vehicle-001")
        self.assertEqual(mslug.device_refs, ["z80", "ym2610"])
        self.assertEqual(mslug.sourcefile, "neogeo.cpp")
        self.assertEqual(mslug.cloneof, "neogeo")
        self.assertEqual(mslug.romof, "neogeo")

        entries = DatGame.objects.filter(dat=dat_file)
        self.assertEqual(entries.count(), 5)
        disk = entries.get(name="mslug", is_disk=True)
        self.assertEqual(disk.machine_id, mslug.pk)
        self.assertEqual(disk.rom_name, "mslug")
        self.assertEqual(disk.merge, "mslug")
        self.assertEqual(disk.status, "good")
        self.assertEqual(disk.rom_region, "ide")
        optional = entries.get(name="mslug", rom_name="sp-s2.sp1")
        self.assertEqual(optional.machine_id, mslug.pk)
        self.assertTrue(optional.optional)
        self.assertEqual(optional.merge, "sp-s2.sp1")
        nodump = entries.get(name="mslug", rom_name="201-s1.bin")
        self.assertEqual(nodump.status, "nodump")
        neogeo = entries.get(name="neogeo")
        self.assertEqual(neogeo.machine_id, machines["neogeo"].pk)
        self.assertEqual(neogeo.description, "Neo-Geo")

    def test_non_mame_import_does_not_create_machine_rows(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(DATA_DIR=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        platform = Platform.objects.get(slug="zxs")
        Game.objects.filter(platform=platform).delete()
        DatFile.objects.filter(platform=platform).delete()
        dat_path = Path(tmp.name) / "tosec.dat"
        dat_path.write_text(TOSEC_DAT, encoding="utf-8")
        import_dat_file(platform, dat_path, source="tosec")

        dat_file = DatFile.objects.get(platform=platform, is_primary=True)
        self.assertFalse(DatMachine.objects.filter(dat=dat_file).exists())
        self.assertFalse(
            DatGame.objects.filter(dat=dat_file, machine__isnull=False).exists()
        )


class DatParserTests(TestCase):
    def test_parse_text_dat_with_crc_and_cloneof(self):
        parsed = parse_dat(TEXT_DAT)
        self.assertEqual(parsed.version, "2026.12.08")
        self.assertEqual(len(parsed.entries), 3)
        entry = parsed.entries[0]
        self.assertEqual(entry.crc, "5A9E3B79")
        self.assertEqual(entry.region, "USA")
        clone = parsed.entries[1]
        self.assertEqual(clone.cloneof, "Super Mario World (USA)")

    def test_parse_xml_pc_dat(self):
        parsed = parse_dat(XML_DAT)
        self.assertEqual(len(parsed.entries), 2)
        self.assertEqual(parsed.entries[0].crc, "5A9E3B79")
        self.assertEqual(parsed.entries[1].cloneof, "Super Mario World (USA)")

    def test_parse_text_dat_file_uses_incremental_parser(self):
        import tempfile
        from pathlib import Path

        from apps.dats.parsers import parse_dat_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.dat"
            path.write_text(TEXT_DAT, encoding="utf-8")
            parsed = parse_dat_file(path)

        self.assertEqual(parsed.version, "2026.12.08")
        self.assertEqual(len(parsed.entries), 3)
        self.assertEqual(parsed.entries[0].crc, "5A9E3B79")

    def test_parse_xml_dat_file_uses_incremental_parser(self):
        import tempfile
        from pathlib import Path

        from apps.dats.parsers import parse_dat_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.xml"
            path.write_text(XML_DAT, encoding="utf-8")
            parsed = parse_dat_file(path)

        self.assertEqual(len(parsed.entries), 2)
        self.assertEqual(parsed.entries[1].cloneof, "Super Mario World (USA)")

    def test_parse_clone_list(self):
        mapping = parse_clone_list(CLONE_LIST)
        self.assertEqual(mapping["super mario world"], "Super Mario World")

    def test_parse_clone_list_preserves_disc_tags(self):
        import json as _json

        clone_list = _json.dumps(
            {
                "variants": [
                    {
                        "group": "Arc Game (Disc 1)",
                        "titles": [
                            {"searchTerm": "Arc Game (Disc 1)"},
                        ],
                    },
                    {
                        "group": "Arc Game (Disc 2)",
                        "titles": [
                            {"searchTerm": "Arc Game (Disc 2)"},
                        ],
                    },
                ]
            }
        )
        mapping = parse_clone_list(clone_list)

        self.assertEqual(
            mapping[normalize_clone_title("Arc Game (USA) (Disc 1)")],
            "Arc Game (Disc 1)",
        )
        self.assertEqual(
            mapping[normalize_clone_title("Arc Game (USA) (Disc 2)")],
            "Arc Game (Disc 2)",
        )

        parsed = parse_dat(
            """clrmamepro (
    name "Disc Test"
    version "1"
)

game (
    name "Arc Game (USA) (Disc 1)"
    region "USA"
    rom ( name "Arc Game (USA) (Disc 1).bin" size 1 crc 11111111 )
)

game (
    name "Arc Game (USA) (Disc 2)"
    region "USA"
    rom ( name "Arc Game (USA) (Disc 2).bin" size 1 crc 22222222 )
)
"""
        )
        apply_variant_groups(parsed.entries, mapping)
        self.assertEqual(
            [entry.variant_group for entry in parsed.entries],
            ["Arc Game (Disc 1)", "Arc Game (Disc 2)"],
        )

    def test_dat_cloneof_groups_localized_titles(self):
        parsed = parse_dat(
            """clrmamepro (
    name "Clone Test"
    version "1"
)

game (
    name "Over the Hedge (USA)"
    region "USA"
    rom ( name "Over the Hedge (USA).iso" size 1 crc 11111111 )
)

game (
    name "Vecinos Invasores (Spain)"
    cloneof "Over the Hedge (USA)"
    region "Spain"
    rom ( name "Vecinos Invasores (Spain).iso" size 1 crc 22222222 )
)

game (
    name "Shark Tale (Europe)"
    region "Europe"
    rom ( name "Shark Tale (Europe).iso" size 1 crc 33333333 )
)
"""
        )

        apply_variant_groups(parsed.entries, {})

        self.assertEqual(
            parsed.entries[0].variant_group, "Over the Hedge (USA)"
        )
        self.assertEqual(
            parsed.entries[1].variant_group, "Over the Hedge (USA)"
        )
        self.assertEqual(parsed.entries[2].variant_group, "")

    def test_dat_cloneof_takes_precedence_over_clone_list(self):
        parsed = parse_dat(
            """clrmamepro (
    name "Clone Precedence Test"
    version "1"
)

game (
    name "Over the Hedge (USA)"
    region "USA"
    rom ( name "Over the Hedge (USA).iso" size 1 crc 11111111 )
)

game (
    name "Vecinos Invasores (Spain)"
    cloneof "Over the Hedge (USA)"
    region "Spain"
    rom ( name "Vecinos Invasores (Spain).iso" size 1 crc 22222222 )
)
"""
        )
        mapping = {
            normalize_clone_title("Over the Hedge (USA)"): "Over the Hedge",
            normalize_clone_title("Vecinos Invasores (Spain)"): "Shark Tale",
        }

        apply_variant_groups(parsed.entries, mapping)

        self.assertEqual(
            [entry.variant_group for entry in parsed.entries],
            ["Over the Hedge", "Over the Hedge"],
        )


class DatIndexTests(TestCase):
    def test_shared_index_resolves_clones_parts_and_crcs(self):
        from apps.dats.index import DatIndex
        from apps.dats.models import DatFile, DatGame

        platform = Platform.objects.create(
            name="Shared Index Platform", slug="shared-index-platform"
        )
        dat = DatFile.objects.create(
            platform=platform, name="Shared Index", is_primary=True
        )
        DatGame.objects.create(
            dat=dat,
            name="Over the Hedge (USA)",
            rom_name="Over the Hedge (USA).iso",
            crc="AAAAAAAA",
            region="USA",
        )
        DatGame.objects.create(
            dat=dat,
            name="Vecinos Invasores (Spain)",
            rom_name="Vecinos Invasores (Spain).iso",
            crc="BBBBBBBB",
            region="Spain",
            cloneof="Over the Hedge (USA)",
        )
        DatGame.objects.create(
            dat=dat,
            name="Side Game (USA) (Side A)",
            rom_name="Side Game (USA) (Side A).bin",
            crc="CCCCCCCC",
            region="USA",
        )
        DatGame.objects.create(
            dat=dat,
            name="Side Game (USA) (Side B)",
            rom_name="Side Game (USA) (Side B).bin",
            crc="DDDDDDDD",
            region="USA",
        )

        index = DatIndex.for_platform(platform)
        parent = index.match_payload("Over the Hedge (USA)")
        child = index.match_payload(
            "Vecinos Invasores (Spain)", "BBBBBBBB"
        )
        self.assertIsNotNone(parent)
        self.assertIsNotNone(child)
        self.assertTrue(parent.variant_group)
        self.assertEqual(child.variant_group, parent.variant_group)

        side_a = index.match_payload("Side Game (USA) (Side A)")
        side_b = index.match_payload("Side Game (USA) (Side B)")
        self.assertEqual(side_a.name, "Side Game (USA) (Side A)")
        self.assertEqual(side_b.name, "Side Game (USA) (Side B)")
        self.assertEqual(
            index.match_payload("renamed-download", "CCCCCCCC").name,
            "Side Game (USA) (Side A)",
        )
        self.assertEqual(
            index.verification_crc_map()["DDDDDDDD"][0],
            "Side Game (USA) (Side B)",
        )
        self.assertEqual(
            {
                entry.name
                for entry in index.entries_for_title(
                    "Side Game (USA) (Side A)"
                )
            },
            {
                "Side Game (USA) (Side A)",
                "Side Game (USA) (Side B)",
            },
        )

    def test_shared_index_is_cached_and_invalidated_by_dat_changes(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from apps.dats.index import DatIndex
        from apps.dats.models import DatFile, DatGame

        platform = Platform.objects.create(
            name="Cached Index Platform", slug="cached-index-platform"
        )
        dat = DatFile.objects.create(
            platform=platform, name="Cached Index", is_primary=True
        )
        first_entry = DatGame.objects.create(
            dat=dat,
            name="Cached Game (USA)",
            rom_name="Cached Game (USA).nes",
            crc="CAFEBABE",
        )

        first = DatIndex.for_platform(platform)
        with CaptureQueriesContext(connection) as queries:
            second = DatIndex.for_platform(platform)
        self.assertIs(first, second)
        self.assertFalse(
            any("dats_datgame" in query["sql"].lower() for query in queries)
        )

        added = DatGame.objects.create(
            dat=dat,
            name="Cached Game (Europe)",
            rom_name="Cached Game (Europe).nes",
            crc="DEADBEEF",
        )
        third = DatIndex.for_platform(platform)
        self.assertIsNot(first, third)
        self.assertEqual(
            third.match_payload("Cached Game (USA)").pk, first_entry.pk
        )
        self.assertEqual(
            third.match_payload("Cached Game (Europe)").pk, added.pk
        )

        dat.clone_list_checksum = "changed"
        dat.save(update_fields=["clone_list_checksum"])
        fourth = DatIndex.for_platform(platform)
        self.assertIsNot(third, fourth)


class DatImportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.platform = Platform.objects.get(slug="snes")
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, content):
        path = Path(self.tmp.name) / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_import_dat_with_clone_list(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)

        result = import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )

        self.assertEqual(result["status"], "imported")
        self.assertEqual(result["entries"], 3)
        dat_file = DatFile.objects.get(platform=self.platform)
        self.assertEqual(dat_file.entry_count, 3)
        entry = DatGame.objects.get(dat=dat_file, name="Super Mario World (USA)")
        self.assertEqual(entry.crc, "5A9E3B79")
        self.assertEqual(entry.variant_group, "Super Mario World")
        # 1G1R is a hard filter: only the USA release of Mario World is stored,
        # under its clean title.
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World",
                status=Game.Status.MISSING,
            ).exists()
        )
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World (Japan)",
            ).exists()
        )

    def test_regional_variants_group_but_editions_stay_separate(self):
        dat = """clrmamepro (
    name "Nintendo - Super Nintendo Entertainment System"
    version "2026.12.08"
)

game (
    name "Ms. Pac-Man (USA) (Namco)"
    region "USA"
    rom ( name "Ms. Pac-Man (USA) (Namco).sfc" size 128 crc 11111111 )
)

game (
    name "Ms. Pac-Man (Europe) (Namco)"
    region "Europe"
    rom ( name "Ms. Pac-Man (Europe) (Namco).sfc" size 128 crc 22222222 )
)

game (
    name "Ms. Pac-Man (USA) (Tengen)"
    region "USA"
    rom ( name "Ms. Pac-Man (USA) (Tengen).sfc" size 128 crc 33333333 )
)
"""
        dat_path = self._write("pacman.dat", dat)

        import_dat_file(self.platform, dat_path)

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertIn("Ms. Pac-Man (Namco)", titles)
        self.assertIn("Ms. Pac-Man (Tengen)", titles)
        self.assertEqual(
            {title for title in titles if "Namco" in title},
            {"Ms. Pac-Man (Namco)"},
        )

    def _ten_yard_dat(self):
        dat = """clrmamepro (
    name "Nintendo - Nintendo Entertainment System"
    version "2026.12.08"
)

game (
    name "10-Yard Fight (Japan) (En)"
    region "Japan"
    rom ( name "10-Yard Fight (Japan) (En).nes" size 128 crc 11111111 )
)

game (
    name "10-Yard Fight (Japan) (En) (Rev 1)"
    region "Japan"
    rom ( name "10-Yard Fight (Japan) (En) (Rev 1).nes" size 128 crc 22222222 )
)

game (
    name "10-Yard Fight (USA) (Retro-Bit Generations)"
    region "USA"
    rom ( name "10-Yard Fight (USA) (Retro-Bit Generations).nes" size 128 crc 33333333 )
)

game (
    name "10-Yard Fight (USA, Europe)"
    region "USA / Europe"
    rom ( name "10-Yard Fight (USA, Europe).nes" size 128 crc 44444444 )
)
"""
        return self._write("ten-yard.dat", dat)

    def test_1g1r_groups_regional_releases_but_keeps_editions(self):
        import_dat_file(self.platform, self._ten_yard_dat())

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        # 1G1R selects the best region for each regional group and version
        # grouping keeps the highest revision, displayed with a clean title.
        self.assertEqual(
            titles,
            {
                "10-Yard Fight",
                "10-Yard Fight (Retro-Bit Generations)",
            },
        )

        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 2
        )

    def test_platform_can_disable_grouping_for_every_release(self):
        self.platform.group_variants = False
        self.platform.group_game_versions = False
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )

        import_dat_file(self.platform, self._ten_yard_dat())

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertEqual(
            titles,
            {
                "10-Yard Fight (Japan) (En)",
                "10-Yard Fight (Japan) (En) (Rev 1)",
                "10-Yard Fight (USA) (Retro-Bit Generations)",
                "10-Yard Fight (USA, Europe)",
            },
        )

        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 4
        )

    def _version_dat(self):
        dat = """clrmamepro (
    name "Nintendo - Super Nintendo Entertainment System"
    version "2026.12.08"
)

game (
    name "Version Game (USA)"
    region "USA"
    rom ( name "Version Game (USA).sfc" size 128 crc 11111111 )
)

game (
    name "Version Game (USA) (Proto 1)"
    region "USA"
    rom ( name "Version Game (USA) (Proto 1).sfc" size 128 crc 22222222 )
)

game (
    name "Version Game (USA) (Proto 2)"
    region "USA"
    rom ( name "Version Game (USA) (Proto 2).sfc" size 128 crc 33333333 )
)

game (
    name "Version Game (Europe) (Proto 1)"
    region "Europe"
    rom ( name "Version Game (Europe) (Proto 1).sfc" size 128 crc 44444444 )
)

game (
    name "Version Game (USA) (Retro-Bit Generations)"
    region "USA"
    rom ( name "Version Game (USA) (Retro-Bit Generations).sfc" size 128 crc 55555555 )
)
"""
        return self._write("version-game.dat", dat)

    def test_version_grouping_keeps_one_prototype_family(self):
        self.platform.group_variants = False
        self.platform.group_game_versions = True
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )

        import_dat_file(self.platform, self._version_dat())

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertEqual(
            titles,
            {
                "Version Game (USA)",
                "Version Game (Europe)",
                "Version Game (USA) (Retro-Bit Generations)",
            },
        )

    def test_version_grouping_can_be_disabled(self):
        self.platform.group_variants = False
        self.platform.group_game_versions = False
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )

        import_dat_file(self.platform, self._version_dat())

        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 5
        )

    def test_platform_can_keep_every_release_without_grouping(self):
        self.platform.group_variants = False
        self.platform.group_game_versions = False
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )
        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)

        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )

        titles = set(
            Game.objects.filter(platform=self.platform).values_list(
                "title", flat=True
            )
        )
        self.assertEqual(
            titles,
            {
                "Super Mario World (USA)",
                "Super Mario World (Japan)",
                "Chrono Trigger (USA)",
            },
        )

    def test_sync_games_preserves_existing_status(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        import_dat_file(self.platform, dat_path)
        game = Game.objects.get(
            platform=self.platform, title="Chrono Trigger"
        )
        game.status = Game.Status.OWNED
        game.save(update_fields=["status"])

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 0)
        game.refresh_from_db()
        self.assertEqual(game.status, Game.Status.OWNED)
        # The Japan release is a regional variant of the USA game even
        # without a clone list, so 1G1R keeps only one of them.
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)


    def test_new_games_follow_platform_monitoring_policy(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        Game.objects.filter(platform=self.platform).delete()
        self.platform.monitored = False
        self.platform.search_missing = True
        self.platform.save(update_fields=["monitored", "search_missing"])

        import_dat_file(self.platform, dat_path)

        games = Game.objects.filter(platform=self.platform)
        self.assertEqual(games.count(), 2)
        self.assertFalse(games.filter(monitored=True).exists())
        self.assertEqual(
            games.filter(status=Game.Status.MISSING).count(), 2
        )

    def test_sync_removes_games_missing_from_dat(self):
        from apps.library.models import GameFile, RootFolder

        dat_path = self._write("test.dat", TEXT_DAT)
        manual = Game.objects.create(
            title="Manual Only Game", platform=self.platform
        )
        root = RootFolder.objects.create(
            path=self.tmp.name, platform=self.platform
        )
        game_file = GameFile.objects.create(
            root=root,
            game=manual,
            relative_path="Manual Only Game.sfc",
            file_name="Manual Only Game.sfc",
        )

        import_dat_file(self.platform, dat_path)

        self.assertFalse(
            Game.objects.filter(pk=manual.pk).exists()
        )
        game_file.refresh_from_db()
        self.assertIsNone(game_file.game)

    def test_changing_priority_updates_stored_games(self):
        from apps.core.models import AppSetting

        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)
        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World",
                region=Game.Region.JAPAN,
            ).exists()
        )

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_regions = [
            "japan",
            "usa",
            "europe",
            "world",
        ]
        settings.save(update_fields=["one_game_one_rom_regions"])

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertEqual(
            Game.objects.get(
                platform=self.platform, title="Super Mario World"
            ).region,
            Game.Region.JAPAN,
        )
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform, title="Chrono Trigger"
            ).exists()
        )

    def test_reapplying_filter_is_idempotent(self):
        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)
        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )

        result = sync_games_from_dat(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)

    def test_disabling_filter_restores_full_catalogue(self):
        from apps.core.models import AppSetting

        dat_path = self._write("test.dat", TEXT_DAT)
        clone_path = self._write("clones.json", CLONE_LIST)
        import_dat_file(
            self.platform, dat_path, clone_list_path=clone_path
        )
        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 2)

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = False
        settings.save(update_fields=["one_game_one_rom_enabled"])

        sync_games_from_dat(self.platform)

        self.assertEqual(Game.objects.filter(platform=self.platform).count(), 3)


class DatSyncTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.platform = Platform.objects.get(slug="snes")
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reapply_ignores_unsaved_dat_file(self):
        """A failed download leaves an unsaved DatFile on the relation cache."""
        from apps.dats.game_sync import reapply_one_game_one_rom

        DatFile(platform=self.platform)
        self.assertFalse(DatFile.objects.filter(platform=self.platform).exists())

        result = reapply_one_game_one_rom(self.platform)

        self.assertEqual(result["created"], 0)
        self.assertEqual(result["dat_entries"], 0)

    @patch("apps.dats.sync._request")
    def test_sync_downloads_and_then_uses_conditional_request(self, request):
        request.side_effect = [
            {
                "content": TEXT_DAT.encode(),
                "etag": '"dat"',
                "last_modified": "Wed, 08 Dec 2026 10:00:00 GMT",
            },
            {
                "content": CLONE_LIST.encode(),
                "etag": '"clone"',
                "last_modified": "",
            },
        ]

        result = sync_platform_dat(self.platform)

        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["entries"], 3)
        dat_file = DatFile.objects.get(platform=self.platform)
        self.assertEqual(dat_file.version, "2026.12.08")
        self.assertEqual(dat_file.etag, '"dat"')
        self.assertEqual(dat_file.clone_list_etag, '"clone"')
        self.assertEqual(DatGame.objects.filter(dat=dat_file).count(), 3)

        request.reset_mock()
        request.side_effect = None
        request.return_value = {
            "content": None,
            "etag": '"dat"',
            "last_modified": "Wed, 08 Dec 2026 10:00:00 GMT",
        }
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(result["entries"], 3)

    def test_platforms_without_source_are_unsupported(self):
        platform = Platform.objects.get(slug="playdate")
        DatFile.objects.filter(platform=platform).delete()
        result = sync_platform_dat(platform)
        self.assertEqual(result["status"], "unsupported")

    def test_arcade_and_amstrad_sources_are_available(self):
        arcade = source_for("arcade")
        self.assertIsNotNone(arcade)
        self.assertEqual(arcade.source, "mame")
        self.assertTrue(arcade.dat_url.endswith("/metadat/mame/MAME.dat"))

        acpc = source_for("acpc")
        self.assertIsNotNone(acpc)
        self.assertEqual(acpc.source, "tosec")
        self.assertTrue(
            acpc.dat_url.endswith("/metadat/tosec/Amstrad%20-%20CPC.dat")
        )

        gx4000 = source_for("amstrad-gx4000")
        self.assertIsNotNone(gx4000)
        self.assertEqual(gx4000.source, "tosec")
        self.assertTrue(
            gx4000.dat_url.endswith(
                "/metadat/tosec/Amstrad%20-%20GX4000.dat"
            )
        )

        zxs = source_for("zxs")
        self.assertIsNotNone(zxs)
        self.assertEqual(zxs.source, "tosec")
        self.assertTrue(
            zxs.dat_url.endswith(
                "/metadat/tosec/Sinclair%20-%20ZX%20Spectrum.dat"
            )
        )

    def test_additional_libretro_sources_are_available(self):
        zx81 = source_for("zx81")
        self.assertIsNotNone(zx81)
        self.assertEqual(zx81.source, "libretro")
        self.assertTrue(
            zx81.dat_url.endswith("/dat/Sinclair%20-%20ZX%2081.dat")
        )

        casio = source_for("casio-loopy")
        self.assertIsNotNone(casio)
        self.assertEqual(casio.source, "no-intro")
        self.assertTrue(casio.dat_url.endswith("/metadat/no-intro/Casio%20-%20Loopy.dat"))

        pc98 = source_for("pc-9800-series")
        self.assertIsNotNone(pc98)
        self.assertEqual(pc98.source, "redump")

        thomson = source_for("thomson-mo5")
        self.assertIsNotNone(thomson)
        self.assertEqual(thomson.source, "tosec")

        switch = source_for("switch")
        self.assertIsNotNone(switch)
        self.assertEqual(switch.source, "libretro")
        self.assertTrue(
            switch.dat_url.endswith(
                "/dat/Nintendo%20-%20Nintendo%20Switch.dat"
            )
        )

        pc88 = source_for("pc-8800-series")
        self.assertIsNotNone(pc88)
        self.assertEqual(pc88.source, "tosec")
        self.assertTrue(pc88.dat_url.endswith("/metadat/tosec/NEC%20-%20PC-88.dat"))

        msx2plus = source_for("msx2plus")
        self.assertIsNotNone(msx2plus)
        self.assertEqual(msx2plus.source, "no-intro")

        pico = source_for("pico")
        self.assertIsNotNone(pico)
        self.assertEqual(pico.source, "libretro")
        self.assertTrue(pico.dat_url.endswith("/dat/PICO-8.dat"))

    def test_dat_file_records_last_check(self):
        dat_file = DatFile.objects.create(
            platform=self.platform,
            name="Cached",
            checksum="abc",
            entry_count=10,
            checked_at=timezone.now(),
        )
        self.assertEqual(dat_file.entry_count, 10)
        self.assertIsNotNone(dat_file.checked_at)

    def test_platforms_can_have_extra_dat_sources(self):
        psp = extra_sources_for("psp")
        self.assertTrue(psp)
        self.assertEqual(
            {source.role for source in psp},
            {"digital", "extras", "music", "video"},
        )
        self.assertTrue(all(not source.is_primary for source in psp))

        xbox = extra_sources_for("xbox360")
        self.assertTrue(any(source.role == "updates" for source in xbox))

    @patch("apps.dats.sync._request")
    @patch("apps.dats.sync.extra_sources_for")
    @patch("apps.dats.sync.source_for")
    def test_primary_and_extra_dats_are_synced_together(
        self, source_for_mock, extra_sources_mock, request
    ):
        source_for_mock.return_value = DatSource(
            "metadat/no-intro/Test Primary.dat", "no-intro"
        )
        extra_sources_mock.return_value = [
            DatSource(
                "metadat/no-intro/Test Digital.dat",
                "no-intro",
                role="digital",
                label="Digital",
                is_primary=False,
            )
        ]
        extra_dat = TEXT_DAT.replace(
            "Super Mario World (Europe)",
            "Digital Only Game (Europe)",
        ).replace(
            "Super Mario World (USA)",
            "Digital Only Game (USA)",
        ).replace(
            "Super Mario World (Japan)",
            "Digital Only Game (Japan)",
        )
        request.side_effect = [
            {
                "content": TEXT_DAT.encode(),
                "etag": '"primary"',
                "last_modified": "",
            },
            {
                "content": extra_dat.encode(),
                "etag": '"extra"',
                "last_modified": "",
            },
        ]

        result = sync_platform_dat(self.platform)

        self.assertEqual(result["status"], "updated")
        self.assertEqual(len(result["extras"]), 1)
        self.assertEqual(result["extras"][0]["status"], "updated")
        dat_files = list(
            DatFile.objects.filter(platform=self.platform).order_by(
                "-is_primary", "pk"
            )
        )
        self.assertEqual(len(dat_files), 2)
        primary, extra = dat_files
        self.assertTrue(primary.is_primary)
        self.assertFalse(extra.is_primary)
        self.assertEqual(extra.role, DatFile.Role.DIGITAL)
        self.assertEqual(extra.label, "Digital")
        self.assertEqual(primary.entry_count, 3)
        self.assertEqual(extra.entry_count, 3)
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform,
                title__contains="Digital Only Game",
            ).exists()
        )
        self.assertEqual(self.platform.dat_file, primary)

    @patch("apps.dats.sync._request")
    def test_manual_import_is_not_overwritten(self, request):
        DatFile.objects.create(
            platform=self.platform,
            name="Official P/C XML",
            source=DatFile.Source.MANUAL,
            entry_count=42,
        )
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "manual")
        self.assertEqual(result["entries"], 42)
        request.assert_not_called()


TOSEC_DAT = """clrmamepro (
    name "Sinclair - ZX Spectrum"
    version "2026.11.14"
)

game (
    name "Bubble Bobble (+3)"
    rom ( name "Bubble Bobble (1987)(Firebird)(+3).dsk" size 78080 crc AAAAAAAA )
)

game (
    name "Bubble Bobble (128K)"
    rom ( name "Bubble Bobble (1987)(Firebird)(128K).z80" size 46536 crc BBBBBBBB )
)

game (
    name "Bubble Bobble (48K-128K)[a]"
    rom ( name "Bubble Bobble (1987)(Firebird)(48K-128K)[a].tap" size 53224 crc CCCCCCCC )
)

game (
    name "Bubble Bobble (Side A)"
    rom ( name "Bubble Bobble (1987)(Firebird)(Side A).tzx" size 40000 crc DDDDDDDD )
)

game (
    name "Bubble Bobble (128K)[h Hack]"
    rom ( name "Bubble Bobble (1987)(Hacker)(128K)[h Hack].z80" size 46536 crc EEEEEEEE )
)

game (
    name "Bubble Bobble 2 (128K)"
    rom ( name "Bubble Bobble 2 (1988)(Firebird)(128K).z80" size 46536 crc FFFFFFFF )
)
"""


class TOSECTitleGroupingTests(TestCase):
    def test_technical_tags_are_ignored_for_grouping(self):
        self.assertEqual(
            normalize_variant_title("Bubble Bobble (128K)[a]"),
            normalize_variant_title("Bubble Bobble (+3)"),
        )
        self.assertEqual(
            normalize_regional_title("Bubble Bobble (48K-128K)"),
            normalize_regional_title("Bubble Bobble (Side A)"),
        )
        self.assertEqual(
            normalize_dat_title("Game (Spain) (Tape 1 of 2 Side A)[m tzxtools]"),
            normalize_dat_title("Game"),
        )

    def test_plain_side_suffixes_use_the_shared_helpers(self):
        from apps.games.titles import (
            normalize_loose_title,
            normalize_release_title,
            release_part_marker,
            release_part_sort_key,
        )

        self.assertEqual(
            normalize_release_title("Insert Coins 2 - Side A (128K) (Spain)"),
            "insert coins 2",
        )
        self.assertEqual(
            normalize_release_title("Insert Coins 2 - Side A (128K) (Spain)"),
            normalize_release_title(
                "Insert Coins 2 (128K) (Spain) (Side A)"
            ),
        )
        self.assertEqual(
            normalize_loose_title("Pokémon - Side A"),
            normalize_loose_title("Pokemon"),
        )
        self.assertEqual(
            release_part_marker("Insert Coins 2 - Side B (128K)"), "sideb"
        )
        self.assertEqual(
            release_part_marker(
                "Bloody Paws (48K-128K) (Spain) (Tape 1 of 2 Side A)"
            ),
            "tape1of2sidea",
        )
        self.assertLess(
            release_part_sort_key("Game (Disc 1)"),
            release_part_sort_key("Game (Disc 2)"),
        )
        self.assertEqual(release_part_marker("Side Arms"), "")

    def test_tosec_formats_collapse_to_one_game_and_match(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(DATA_DIR=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        platform = Platform.objects.get(slug="zxs")
        Game.objects.filter(platform=platform).delete()
        DatFile.objects.filter(platform=platform).delete()
        dat_path = Path(tmp.name) / "zxs.dat"
        dat_path.write_text(TOSEC_DAT, encoding="utf-8")
        import_dat_file(platform, dat_path, source="tosec")

        games = Game.objects.filter(platform=platform)
        self.assertEqual(games.count(), 2)
        self.assertEqual(
            set(games.values_list("title", flat=True)),
            {"Bubble Bobble", "Bubble Bobble 2"},
        )

        index = build_game_index(platform)
        for variant in (
            "Bubble Bobble (+3)",
            "Bubble Bobble (128K)",
            "Bubble Bobble (48K-128K)[a]",
            "Bubble Bobble (Side A)",
            "Bubble Bobble (128K)[h Hack]",
        ):
            self.assertIsNotNone(
                index.match_dat_entry(variant), variant
            )

    def test_clean_title_keeps_edition_qualifiers(self):
        self.assertEqual(
            clean_title("Bubble Bobble (128K)[h Hack]"), "Bubble Bobble"
        )
        self.assertEqual(
            clean_title("After the War (Spain) (Disk 1)[tr ru]"),
            "After the War",
        )
        self.assertEqual(
            clean_title("Ms. Pac-Man (USA) (Namco) (Rev 2)"),
            "Ms. Pac-Man (Namco)",
        )
        self.assertEqual(
            clean_title("Game (Europe) (Proto 2)", keep_region=True),
            "Game (Europe)",
        )

    def test_version_ranking_prefers_newest_build(self):
        # Lower rank is better.
        self.assertLess(
            version_rank("Game (v1.10)"), version_rank("Game (v1.9)")
        )
        self.assertLess(
            version_rank("Game (Rev 3)"), version_rank("Game (Rev 1)")
        )
        self.assertLess(
            version_rank("Game (Proto 3)"), version_rank("Game (Proto 1)")
        )
        self.assertLess(version_rank("Game"), version_rank("Game (Rev 3)"))
        self.assertLess(
            version_rank("Game (Rev 3)"), version_rank("Game (Proto 3)")
        )
        self.assertLess(
            version_rank("Game (128K)"),
            version_rank("Game (128K)[h Hack]"),
        )
        self.assertLess(
            version_rank("Game (128K)[!]"),
            version_rank("Game (128K)[b]"),
        )

    def test_selection_prefers_region_priority_before_revision(self):
        from apps.dats.game_sync import _selected_dat_entry_names

        dat = parse_dat(
            """clrmamepro (
    name "Region Priority Test"
)

game (
    name "Region Game (USA)"
    region "USA"
    rom ( name "usa.sfc" size 1 crc 11111111 )
)

game (
    name "Region Game (Spain) (Rev 1)"
    region "Spain"
    rom ( name "spain.sfc" size 1 crc 22222222 )
)
"""
        )

        selected = _selected_dat_entry_names(
            dat.entries, ["spain", "usa"], True
        )

        self.assertEqual(selected, {"Region Game (Spain) (Rev 1)"})

    def test_selection_keeps_best_revision_and_drops_other_regions(self):
        from apps.dats.game_sync import _selected_dat_entry_names

        dat = parse_dat(
            """clrmamepro (
    name "Ranking Test"
)

game (
    name "Rank Game (USA) (Rev 1)"
    region "USA"
    rom ( name "rank1.z80" size 1 crc 11111111 )
)

game (
    name "Rank Game (USA) (Rev 3)"
    region "USA"
    rom ( name "rank3.z80" size 1 crc 33333333 )
)

game (
    name "Spain Only (Spain)"
    region "Spain"
    rom ( name "spain.z80" size 1 crc 22222222 )
)
"""
        )

        selected = _selected_dat_entry_names(
            dat.entries, ["usa", "europe", "world", "japan"], True
        )

        self.assertEqual(selected, {"Rank Game (USA) (Rev 3)"})
