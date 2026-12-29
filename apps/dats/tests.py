import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.db.models.signals import post_delete
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.dats.game_sync import sync_games_from_dat
from apps.dats.mame_sets import (
    MameSetResolver,
    normalize_set_layout,
)
from apps.dats.models import DatFile, DatGame, DatMachine
from apps.dats.parsers import (
    ParsedDat,
    ParsedEntry,
    apply_variant_groups,
    normalize_clone_title,
    parse_clone_list,
    parse_dat,
)
from apps.dats.sources import (
    DAT_SOURCES,
    DatSource,
    extra_sources_for,
    source_for,
)
from apps.dats.sync import (
    _replace_entries,
    import_dat_file,
    sync_platform_dat,
)
from apps.dats.tdc import filter_tdc_entries, is_tdc_noise_name
from apps.games.catalogue import CatalogueRules, family_key
from apps.games.models import Game
from apps.games.titles import (
    clean_title,
    normalize_dat_title,
    normalize_regional_title,
    normalize_release_title,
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

TDC_DAT = """DOSCenter (
\tName:The DOS Collection .dat
\tDescription: everything we've done so far!
\tVersion: 0.24+
\tDate: Sunday, December 27, 2026@00:01
\tAuthor: hargle
\tHomepage: http://totaldoscollection.org
\tComment: The daily build
)

game (
\tname "Bubble Bobble (1987)(Taito) [Action].zip"
\tfile ( name BOB.EXE size 100 date 1987/01/01 12:00:00 crc AAAAAAAA )
\tfile ( name DATA.DAT size 200 date 1987/01/01 12:00:01 crc BBBBBBBB )
)

game (
\tname "Bubble Bobble (1987)(Taito) [Crack].zip"
\tfile ( name CRACK.TXT size 50 date 2014/12/06 13:35:22 crc CCCCCCCC )
)

game (
\tname "Dune II - The Building of a Dynasty v1.07 (1992)(Virgin Games, Inc.) [Strategy].zip"
\tfile ( name DUNE.EXE size 300 date 1992/01/01 12:00:00 crc DDDDDDDD )\n\tfile ( name (QUEEND1.DAT size 50 date 1992/01/01 12:00:01 crc EEEEEEEE )\n\tfile ( name # L"sung.txt size 60 date 1992/01/01 12:00:02 crc FFFFFFFF )
)
"""

TDC_DAT_UPDATED = TDC_DAT + """

game (
	name "New TDC Game (1990)(Publisher) [Action].zip"
	file ( name NEW.EXE size 10 date 1990/01/01 00:00:00 crc 1234ABCD )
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


MAME_PACMAN_LISTXML = """<?xml version="1.0"?>
<mame build="0.289">
  <machine name="puckman" sourcefile="pacman/pacman.cpp" runnable="yes">
    <description>Puck Man (Japan, set 1)</description>
    <year>1980</year>
    <manufacturer>Namco</manufacturer>
    <rom name="pm1_prg1.6e" size="2048" crc="f36e88ab" sha1="813cecf44bf5464b1aed64b36f5047e4c79ba176" region="maincpu" offset="0" status="good"/>
    <rom name="pm1_prg2.6k" size="2048" crc="618bd9b3" sha1="b9ca52b63a49ddece768378d331deebbe34fe177" region="maincpu" offset="800" status="good"/>
    <rom name="pm1_prg3.6f" size="2048" crc="7d177853" sha1="9b5ddaaa8b564654f97af193dbcc29f81f230a25" region="maincpu" offset="1000" status="good"/>
    <rom name="pm1_prg4.6m" size="2048" crc="d3e8914c" sha1="c2f00e1773c6864435f29c8b7f44f2ef85d227d3" region="maincpu" offset="1800" status="good"/>
    <rom name="pm1_prg5.6h" size="2048" crc="6bf4f625" sha1="afe72fdfec66c145b53ed865f98734686b26e921" region="maincpu" offset="2000" status="good"/>
    <rom name="pm1_prg6.6n" size="2048" crc="a948ce83" sha1="08759833f7e0690b2ccae573c929e2a48e5bde7f" region="maincpu" offset="2800" status="good"/>
    <rom name="pm1_prg7.6j" size="2048" crc="b6289b26" sha1="d249fa9cdde774d5fee7258147cd25fa3f4dc2b3" region="maincpu" offset="3000" status="good"/>
    <rom name="pm1_prg8.6p" size="2048" crc="17a88c13" sha1="eb462de79f49b7aa8adb0cc6d31535b10550c0ce" region="maincpu" offset="3800" status="good"/>
    <rom name="pm1_chg1.5e" size="2048" crc="2066a0b7" sha1="6d4ccc27d6be185589e08aa9f18702b679e49a4a" region="gfx1" offset="0" status="good"/>
    <rom name="pm1_chg2.5h" size="2048" crc="3591b89d" sha1="79bb456be6c39c1ccd7d077fbe181523131fb300" region="gfx1" offset="800" status="good"/>
    <rom name="pm1_chg3.5f" size="2048" crc="9e39323a" sha1="be933e691df4dbe7d12123913c3b7b7b585b7a35" region="gfx1" offset="1000" status="good"/>
    <rom name="pm1_chg4.5j" size="2048" crc="1b1d9096" sha1="53771c573051db43e7185b1d188533056290a620" region="gfx1" offset="1800" status="good"/>
    <rom name="pm1-1.7f" size="32" crc="2fc650bd" sha1="8d0268dee78e47c712202b0ec4f1f51109b1f2a5" region="proms" offset="0" status="good"/>
    <rom name="pm1-4.4a" size="256" crc="3eb3a8e4" sha1="19097b5f60d1030f8b82d9f1d3a241f93e5c75d6" region="proms" offset="20" status="good"/>
    <rom name="pm1-3.1m" size="256" crc="a9cc86bf" sha1="bbcec0570aeceb582ff8238a4bc8546a23430081" region="namco" offset="0" status="good"/>
    <rom name="pm1-2.3m" size="256" crc="77245b66" sha1="0c4d0bee858b97632411c440bea6948a74759746" region="namco" offset="100" status="good"/>
  </machine>
  <machine name="pacman" sourcefile="pacman/pacman.cpp" cloneof="puckman" romof="puckman" runnable="yes">
    <description>Pac-Man (Midway)</description>
    <year>1980</year>
    <manufacturer>Namco (Midway license)</manufacturer>
    <rom name="pacman.6e" size="4096" crc="c1e6ab10" sha1="e87e059c5be45753f7e9f33dff851f16d6751181" region="maincpu" offset="0" status="good"/>
    <rom name="pacman.6f" size="4096" crc="1a6fb2d4" sha1="674d3a7f00d8be5e38b1fdc208ebef5a92d38329" region="maincpu" offset="1000" status="good"/>
    <rom name="pacman.6h" size="4096" crc="bcdd1beb" sha1="8e47e8c2c4d6117d174cdac150392042d3e0a881" region="maincpu" offset="2000" status="good"/>
    <rom name="pacman.6j" size="4096" crc="817d94e3" sha1="d4a70d56bb01d27d094d73db8667ffb00ca69cb9" region="maincpu" offset="3000" status="good"/>
    <rom name="pacman.5e" size="4096" crc="0c944964" sha1="06ef227747a440831c9a3a613b76693d52a2f0a9" region="gfx1" offset="0" status="good"/>
    <rom name="pacman.5f" size="4096" crc="958fedf9" sha1="4a937ac02216ea8c96477d4a15522070507fb599" region="gfx1" offset="1000" status="good"/>
    <rom name="82s123.7f" merge="pm1-1.7f" size="32" crc="2fc650bd" sha1="8d0268dee78e47c712202b0ec4f1f51109b1f2a5" region="proms" offset="0" status="good"/>
    <rom name="82s126.4a" merge="pm1-4.4a" size="256" crc="3eb3a8e4" sha1="19097b5f60d1030f8b82d9f1d3a241f93e5c75d6" region="proms" offset="20" status="good"/>
    <rom name="82s126.1m" merge="pm1-3.1m" size="256" crc="a9cc86bf" sha1="bbcec0570aeceb582ff8238a4bc8546a23430081" region="namco" offset="0" status="good"/>
    <rom name="82s126.3m" merge="pm1-2.3m" size="256" crc="77245b66" sha1="0c4d0bee858b97632411c440bea6948a74759746" region="namco" offset="100" status="good"/>
  </machine>
</mame>
"""


MAME_GALAGA_LISTXML = """<?xml version="1.0"?>
<mame build="0.289">
  <machine name="galaga" sourcefile="namco/galaga.cpp" runnable="yes">
    <description>Galaga (Namco rev. B)</description>
    <year>1981</year>
    <manufacturer>Namco</manufacturer>
    <rom name="gg1_1b.3p" size="4096" crc="ab036c9f" region="maincpu" offset="0"/>
    <rom name="gg1_2b.3m" size="4096" crc="d9232240" region="maincpu" offset="1000"/>
    <rom name="gg1_3.2m" size="4096" crc="753ce503" region="maincpu" offset="2000"/>
    <rom name="gg1_4b.2l" size="4096" crc="499fcc76" region="maincpu" offset="3000"/>
    <rom name="gg1_5b.3f" size="4096" crc="bb5caae3" region="sub" offset="0"/>
    <rom name="gg1_7b.2c" size="4096" crc="d016686b" region="sub2" offset="0"/>
    <rom name="gg1_9.4l" size="4096" crc="58b2f47c" region="gfx1" offset="0"/>
    <rom name="gg1_11.4d" size="4096" crc="ad447c80" region="gfx2" offset="0"/>
    <rom name="gg1_10.4f" size="4096" crc="dd6f1afc" region="gfx2" offset="1000"/>
    <rom name="prom-5.5n" size="32" crc="54603c6b" region="proms" offset="0"/>
    <rom name="prom-4.2n" size="256" crc="59b6edab" region="proms" offset="20"/>
    <rom name="prom-3.1c" size="256" crc="4a04bb6b" region="proms" offset="120"/>
    <rom name="prom-1.1d" size="256" crc="7a2815b4" region="namco" offset="0"/>
    <rom name="prom-2.5c" size="256" crc="77245b66" region="namco" offset="100"/>
    <device_ref tag=":maincpu" name="z80"/>
    <device_ref tag=":51xx" name="namco51"/>
    <device_ref tag=":54xx" name="namco54"/>
  </machine>
  <machine name="namco51" sourcefile="namco/namco51.cpp" isdevice="yes" runnable="no">
    <description>Namco 51xx</description>
    <rom name="51xx.bin" size="1024" crc="c2f57ef8" region="mcu" offset="0"/>
    <device_ref tag=":_tmp:mcu" name="mb8843"/>
  </machine>
  <machine name="namco54" sourcefile="namco/namco54.cpp" isdevice="yes" runnable="no">
    <description>Namco 54xx</description>
    <rom name="54xx.bin" size="1024" crc="ee7357e0" region="mcu" offset="0"/>
    <device_ref tag=":_tmp:mcu" name="mb8844"/>
  </machine>
</mame>
"""


MAME_CONFLICT_LISTXML = """<?xml version="1.0"?>
<mame build="0.289">
  <machine name="conflict" runnable="yes">
    <description>Conflict fixture</description>
    <rom name="same.bin" size="8" crc="aaaaaaaa" region="a" offset="0"/>
    <rom name="same.bin" size="8" crc="aaaaaaaa" region="b" offset="0"/>
    <rom name="shared.bin" size="4" crc="11111111" region="maincpu" offset="0"/>
    <device_ref tag=":dev" name="romdevice"/>
  </machine>
  <machine name="romdevice" isdevice="yes" runnable="no">
    <description>ROM device</description>
    <rom name="same.bin" size="8" crc="aaaaaaaa" region="dev" offset="0"/>
    <rom name="shared.bin" size="4" crc="22222222" region="dev" offset="0"/>
  </machine>
</mame>
"""


class MameSetDefinitionTests(TestCase):
    def test_non_merged_clone_uses_xml_rom_names_and_dependencies(self):
        parsed = parse_dat(MAME_PACMAN_LISTXML)
        resolver = MameSetResolver.from_parsed_dat(parsed)

        pacman = resolver.definition("pacman")
        self.assertEqual(pacman.machine, "pacman")
        self.assertEqual(pacman.layout, "non-merged")
        self.assertEqual(pacman.zip_name, "pacman.zip")
        self.assertEqual(
            {member.name for member in pacman.members},
            {
                "pacman.6e",
                "pacman.6f",
                "pacman.6h",
                "pacman.6j",
                "pacman.5e",
                "pacman.5f",
                "82s123.7f",
                "82s126.4a",
                "82s126.1m",
                "82s126.3m",
            },
        )
        self.assertNotIn(
            "pm1-1.7f", {member.name for member in pacman.members}
        )
        shared = next(
            member for member in pacman.members if member.name == "82s123.7f"
        )
        self.assertEqual(shared.merge, "pm1-1.7f")
        self.assertEqual(shared.source, "pacman")
        self.assertEqual(shared.size, 32)
        self.assertEqual(shared.crc, "2FC650BD")
        self.assertEqual(shared.region, "proms")
        self.assertTrue(shared.required)
        self.assertEqual(pacman.dependencies, ("puckman",))
        self.assertEqual(pacman.embedded_dependencies, ())
        self.assertEqual(pacman.external_dependencies, ())
        self.assertEqual(pacman.conflicts, ())
        self.assertEqual(
            len(pacman.required_members), len(pacman.members)
        )

        split = resolver.definition("pacman", layout="split")
        self.assertEqual(
            {member.name for member in split.members},
            {
                "pacman.6e",
                "pacman.6f",
                "pacman.6h",
                "pacman.6j",
                "pacman.5e",
                "pacman.5f",
            },
        )
        self.assertEqual(split.dependencies, ("puckman",))
        self.assertEqual(split.external_dependencies, ("puckman",))
        self.assertEqual(split.embedded_dependencies, ())

        parent = resolver.definition("puckman")
        self.assertEqual(len(parent.members), 16)
        self.assertIn(
            "pm1-1.7f", {member.name for member in parent.members}
        )
        self.assertEqual(parent.dependencies, ())
        parent_split = resolver.definition("puckman", layout="split")
        self.assertEqual(len(parent_split.members), 16)

    def test_older_game_tag_listxml_uses_same_set_rules(self):
        older_xml = """<?xml version="1.0"?>
<mame build="0.106">
  <game name="puckman" runnable="yes">
    <description>PuckMan</description>
    <rom name="puckman.6e" size="4096" crc="aaaaaaaa" region="maincpu"/>
    <rom name="pacman.5e" size="4096" crc="bbbbbbbb" region="gfx1"/>
  </game>
  <game name="newpuckx" cloneof="puckman" romof="puckman" runnable="yes">
    <description>New Puck-X</description>
    <rom name="newpuck.6e" size="4096" crc="cccccccc" region="maincpu"/>
    <rom name="pacman.6f" merge="puckman.6e" size="4096" crc="aaaaaaaa" region="maincpu"/>
    <rom name="pacman.5e" merge="pacman.5e" size="4096" crc="bbbbbbbb" region="gfx1"/>
  </game>
</mame>
"""
        resolver = MameSetResolver.from_parsed_dat(parse_dat(older_xml))
        non_merged = resolver.definition("newpuckx")
        self.assertEqual(
            [member.name for member in non_merged.members],
            ["newpuck.6e", "pacman.6f", "pacman.5e"],
        )
        self.assertEqual(
            [member.merge for member in non_merged.members],
            ["", "puckman.6e", "pacman.5e"],
        )
        split = resolver.definition("newpuckx", layout="split")
        self.assertEqual(
            [member.name for member in split.members], ["newpuck.6e"]
        )
        self.assertEqual(split.external_dependencies, ("puckman",))

    def test_non_merged_embeds_device_roms_and_split_keeps_dependencies(self):
        parsed = parse_dat(MAME_GALAGA_LISTXML)
        resolver = MameSetResolver.from_parsed_dat(parsed)

        galaga = resolver.definition("galaga")
        self.assertEqual(len(galaga.members), 16)
        names = {member.name for member in galaga.members}
        self.assertIn("gg1_1b.3p", names)
        self.assertIn("51xx.bin", names)
        self.assertIn("54xx.bin", names)
        self.assertEqual(
            next(
                member for member in galaga.members
                if member.name == "51xx.bin"
            ).source,
            "namco51",
        )
        self.assertEqual(
            galaga.dependencies, ("namco51", "namco54")
        )
        self.assertEqual(
            galaga.embedded_dependencies, ("namco51", "namco54")
        )
        self.assertEqual(galaga.external_dependencies, ())

        split = resolver.definition("galaga", layout="split")
        self.assertEqual(len(split.members), 14)
        split_names = {member.name for member in split.members}
        self.assertNotIn("51xx.bin", split_names)
        self.assertNotIn("54xx.bin", split_names)
        self.assertEqual(split.dependencies, ("namco51", "namco54"))
        self.assertEqual(split.external_dependencies, ("namco51", "namco54"))
        self.assertEqual(split.embedded_dependencies, ())

    def test_optional_nodump_and_disks_are_classified_outside_zip_roms(self):
        parsed = parse_dat(MAME_LISTXML)
        resolver = MameSetResolver.from_parsed_dat(parsed)

        mslug = resolver.definition("mslug")
        self.assertEqual(
            [member.name for member in mslug.members],
            ["201-p1.bin", "sp-s2.sp1", "201-s1.bin"],
        )
        self.assertEqual(
            [member.name for member in mslug.required_members],
            ["201-p1.bin"],
        )
        optional = mslug.optional_members[0]
        self.assertEqual(optional.name, "sp-s2.sp1")
        self.assertTrue(optional.optional)
        self.assertFalse(optional.required)
        self.assertEqual(optional.merge, "sp-s2.sp1")
        nodump = mslug.known_missing_members[0]
        self.assertEqual(nodump.name, "201-s1.bin")
        self.assertTrue(nodump.known_missing)
        self.assertFalse(nodump.required)
        self.assertEqual([disk.name for disk in mslug.disks], ["mslug"])
        self.assertTrue(mslug.disks[0].is_disk)
        self.assertNotIn("mslug", {member.name for member in mslug.members})
        self.assertEqual(mslug.dependencies, ("neogeo",))
        self.assertEqual(mslug.external_dependencies, ())

        split = resolver.definition("mslug", layout="split")
        self.assertEqual(
            [member.name for member in split.members],
            ["201-p1.bin", "201-s1.bin"],
        )
        self.assertEqual(split.optional_members, ())
        self.assertEqual(
            [member.name for member in split.known_missing_members],
            ["201-s1.bin"],
        )
        self.assertEqual([disk.name for disk in split.disks], ["mslug"])
        self.assertEqual(split.external_dependencies, ("neogeo",))

    def test_duplicate_members_dedupe_and_conflicts_are_reported(self):
        parsed = parse_dat(MAME_CONFLICT_LISTXML)
        resolver = MameSetResolver.from_parsed_dat(parsed)

        result = resolver.definition("conflict")
        self.assertEqual(
            [member.name for member in result.members],
            ["same.bin", "shared.bin"],
        )
        self.assertEqual(result.members[0].source, "conflict")
        self.assertEqual(result.members[1].source, "conflict")
        self.assertEqual(result.embedded_dependencies, ("romdevice",))
        self.assertEqual(len(result.conflicts), 1)
        conflict = result.conflicts[0]
        self.assertEqual(conflict.name, "shared.bin")
        self.assertEqual(conflict.existing.source, "conflict")
        self.assertEqual(conflict.existing.crc, "11111111")
        self.assertEqual(conflict.incoming.source, "romdevice")
        self.assertEqual(conflict.incoming.crc, "22222222")

    def test_layout_normalization_and_validation(self):
        self.assertEqual(normalize_set_layout("nonmerged"), "non-merged")
        self.assertEqual(normalize_set_layout("non_merged"), "non-merged")
        self.assertEqual(normalize_set_layout("SPLIT"), "split")
        self.assertEqual(normalize_set_layout("merged"), "merged")
        self.assertEqual(normalize_set_layout("MERGED"), "merged")
        self.assertEqual(normalize_set_layout(None), "non-merged")
        with self.assertRaisesRegex(ValueError, "Unknown"):
            normalize_set_layout("folder")

        parsed = parse_dat(MAME_LISTXML)
        resolver = MameSetResolver.from_parsed_dat(parsed)
        with self.assertRaises(KeyError):
            resolver.definition("missing")
        merged = resolver.definition("mslug", layout="merged")
        self.assertEqual(merged.archive_machine, "mslug")

    def test_merged_layout_combines_parent_and_clone_roms_in_parent(self):
        parsed = parse_dat(MAME_PACMAN_LISTXML)
        resolver = MameSetResolver.from_parsed_dat(parsed)

        parent = resolver.definition("puckman", layout="merged")
        clone = resolver.definition("pacman", layout="merged")
        self.assertEqual(parent.archive_machine, "puckman")
        self.assertEqual(parent.zip_name, "puckman.zip")
        self.assertEqual(clone.archive_machine, "puckman")
        self.assertEqual(clone.zip_name, "puckman.zip")
        self.assertEqual(set(parent.family), {"puckman", "pacman"})
        self.assertEqual(
            [member.name for member in parent.members],
            [member.name for member in clone.members],
        )
        names = {member.name for member in parent.members}
        self.assertIn("pm1_prg1.6e", names)
        self.assertIn("pacman.6e", names)
        self.assertIn("pacman.5f", names)
        self.assertIn("pm1-1.7f", names)
        self.assertNotIn("82s123.7f", names)
        split_parent = {
            member.name
            for member in resolver.definition(
                "puckman", layout="split"
            ).members
        }
        split_clone = {
            member.name
            for member in resolver.definition(
                "pacman", layout="split"
            ).members
        }
        self.assertNotIn("pacman.6e", split_parent)
        self.assertIn("pacman.6e", split_clone)
        self.assertNotIn("82s123.7f", split_clone)
        self.assertEqual(names, split_parent | split_clone)

    def test_resolver_reads_persisted_mame_models(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(DATA_DIR=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        platform = Platform.objects.get(slug="arcade")
        Game.objects.filter(platform=platform).delete()
        DatFile.objects.filter(platform=platform).delete()
        dat_path = Path(tmp.name) / "mame.xml"
        dat_path.write_text(MAME_PACMAN_LISTXML, encoding="utf-8")
        import_dat_file(platform, dat_path, source=DatFile.Source.MAME)

        dat_file = DatFile.objects.get(platform=platform, is_primary=True)
        resolver = MameSetResolver.from_dat_file_machine(
            dat_file, "pacman", layout="split"
        )
        pacman = resolver.definition("pacman", layout="split")
        self.assertEqual(
            {member.name for member in pacman.members},
            {
                "pacman.6e",
                "pacman.6f",
                "pacman.6h",
                "pacman.6j",
                "pacman.5e",
                "pacman.5f",
            },
        )
        self.assertEqual(pacman.dependencies, ("puckman",))
        self.assertEqual(pacman.zip_name, "pacman.zip")


class MameSourceTests(TestCase):
    SAMPLE_PAGE = """
    <html><body><table>
      <tr><td><strong>0.1</strong></td><td>05/02/1997</td>
          <td><a href="https://www.progettosnaps.net/download/?tipo=dat_mame&amp;file=/dats/MAME/packs/MAME_Dats_001.7z">Download</a></td></tr>
      <tr><td><strong>0.<span>2</span></strong></td><td>09/02/1997</td>
          <td><a href="https://www.progettosnaps.net/download/?tipo=dat_mame&amp;file=/dats/MAME/packs/MAME_Dats_002.7z">Download</a></td></tr>
      <tr><td><strong>0.37 <span>(0.37b1)</span></strong></td><td>06/04/2000</td>
          <td><a href="https://www.progettosnaps.net/download/?tipo=dat_mame&amp;file=/dats/MAME/packs/MAME_Dats_037b1.7z">Download</a></td></tr>
      <tr><td><strong>0.2<span>89</span></strong></td><td>31/07 /20 26</td>
          <td><a href="https://www.progettosnaps.net/download/?tipo=dat_mame&amp;file=/dats/MAME/packs/MAME_Dats_289.7z">Download</a></td></tr>
    </table></body></html>
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.override = override_settings(DATA_DIR=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(self.tmp.cleanup)

    def _package_bytes(self, version, xml_text, member_dir="DATs"):
        import io

        import py7zr

        buffer = io.BytesIO()
        with py7zr.SevenZipFile(buffer, "w") as archive:
            archive.writestr(
                xml_text.encode(), f"{member_dir}/MAME {version}.dat"
            )
        return buffer.getvalue()

    def test_version_page_parsing_and_package_urls(self):
        from apps.dats.mame_source import (
            parse_progetto_snaps_versions,
            progetto_snaps_package_url,
        )

        versions = parse_progetto_snaps_versions(self.SAMPLE_PAGE)
        self.assertEqual(
            [item.version for item in versions],
            ["0.289", "0.37b1", "0.2", "0.1"],
        )
        latest = versions[0]
        self.assertEqual(latest.date, "31/07/2026")
        self.assertTrue(latest.download_url.endswith("MAME_Dats_289.7z"))
        old = next(item for item in versions if item.version == "0.37b1")
        self.assertTrue(old.download_url.endswith("MAME_Dats_037b1.7z"))
        self.assertTrue(
            progetto_snaps_package_url("0.1").endswith("MAME_Dats_001.7z")
        )
        self.assertTrue(
            progetto_snaps_package_url("0.37b1").endswith(
                "MAME_Dats_037b1.7z"
            )
        )
        self.assertTrue(
            progetto_snaps_package_url("0.289").endswith(
                "MAME_Dats_289.7z"
            )
        )

    @patch("apps.dats.mame_source._fetch_versions_html")
    def test_refresh_caches_versions_and_detects_newer(self, fetch_html):
        from apps.dats.mame_source import (
            cached_mame_versions,
            latest_mame_version,
            mame_update_available,
            refresh_mame_versions,
        )

        fetch_html.return_value = self.SAMPLE_PAGE
        versions = refresh_mame_versions()
        self.assertEqual(versions[0].version, "0.289")
        cached = cached_mame_versions()
        self.assertEqual(
            [item.version for item in cached],
            ["0.289", "0.37b1", "0.2", "0.1"],
        )
        self.assertEqual(latest_mame_version().version, "0.289")
        self.assertTrue(mame_update_available("0.288"))
        self.assertFalse(mame_update_available("0.289"))
        self.assertFalse(mame_update_available(""))

    @patch("apps.dats.mame_source.stream_url_to_file")
    def test_fetch_extracts_and_keeps_each_cached_version(self, stream):
        import hashlib

        from apps.dats.mame_source import (
            cached_mame_dat_path,
            fetch_progetto_snaps_dat,
            mame_cache_meta_path,
            mame_dat_cache_path,
            normalize_mame_version,
            read_mame_cache_meta,
        )

        packages = {
            "0.289": self._package_bytes("0.289", MAME_PACMAN_LISTXML),
            "0.290": self._package_bytes("0.290", MAME_GALAGA_LISTXML),
        }

        def fake_stream(url, destination, **kwargs):
            version = "0.290" if "290" in url else "0.289"
            payload = packages[version]
            Path(destination).write_bytes(payload)
            return {
                "not_modified": False,
                "path": Path(destination),
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "etag": "",
                "last_modified": "",
            }

        stream.side_effect = fake_stream
        first, first_meta = fetch_progetto_snaps_dat("0.289")
        second, second_meta = fetch_progetto_snaps_dat("0.290")

        self.assertIn("pacman", first.read_text(encoding="utf-8"))
        self.assertIn("galaga", second.read_text(encoding="utf-8"))
        self.assertEqual(first, mame_dat_cache_path("0.289"))
        self.assertNotEqual(first, second)
        self.assertTrue(cached_mame_dat_path("0.289").exists())
        self.assertTrue(cached_mame_dat_path("0.290").exists())
        self.assertEqual(first_meta["version"], "0.289")
        self.assertEqual(second_meta["version"], "0.290")
        self.assertTrue(first_meta["package_url"].endswith("MAME_Dats_289.7z"))
        self.assertEqual(read_mame_cache_meta("0.289")["dat_sha256"], first_meta["dat_sha256"])
        self.assertTrue(mame_cache_meta_path("0.290").exists())

        # A second request for a cached pinned version is served locally.
        calls = stream.call_count
        again, again_meta = fetch_progetto_snaps_dat("0.289")
        self.assertEqual(again, first)
        self.assertEqual(again_meta["dat_sha256"], first_meta["dat_sha256"])
        self.assertEqual(stream.call_count, calls)
        self.assertEqual(normalize_mame_version("0.289 (mame0289)"), "0.289")


class MameVersionedSyncTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.override = override_settings(DATA_DIR=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.addCleanup(self.tmp.cleanup)
        self.platform = Platform.objects.get(slug="arcade")
        self.platform.managed = True
        self.platform.mame_dat_source = "progetto-snaps"
        self.platform.set_layout = "non-merged"
        self.platform.mame_version = "0.289"
        self.platform.save(
            update_fields=[
                "managed",
                "mame_dat_source",
                "set_layout",
                "mame_version",
            ]
        )
        Game.objects.filter(platform=self.platform).delete()
        DatFile.objects.filter(platform=self.platform).delete()

    def _seed_cache(self, version, xml_text):
        from apps.dats.mame_source import store_mame_dat_in_cache

        source = Path(self.tmp.name) / f"source-{version}.xml"
        source.write_text(xml_text, encoding="utf-8")
        path, _meta = store_mame_dat_in_cache(version, source)
        return path

    def test_sync_uses_pinned_version_and_switches_without_deleting_cache(self):
        from apps.dats.mame_source import (
            progetto_snaps_package_url,
        )

        self._seed_cache("0.289", MAME_PACMAN_LISTXML)
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(
            result["entries"],
            len(parse_dat(MAME_PACMAN_LISTXML).entries),
        )
        dat_file = DatFile.objects.get(platform=self.platform, is_primary=True)
        self.assertEqual(dat_file.source, DatFile.Source.MAME)
        self.assertEqual(dat_file.version, "0.289")
        self.assertEqual(
            dat_file.source_url, progetto_snaps_package_url("0.289")
        )
        self.assertEqual(dat_file.machines.count(), 2)
        self.assertTrue(dat_file.checksum)
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_version, "0.289")
        self.assertEqual(self.platform.set_layout, "non-merged")

        checked_before = dat_file.checked_at
        unchanged = sync_platform_dat(self.platform)
        self.assertEqual(unchanged["status"], "unchanged")
        self.assertEqual(unchanged["entries"], dat_file.entry_count)
        dat_file.refresh_from_db()
        self.assertGreaterEqual(dat_file.checked_at, checked_before)

        # Switching the pinned version imports the new cached DAT but leaves
        # the previous version in the per-version cache.
        self._seed_cache(
            "0.290", MAME_GALAGA_LISTXML.replace('build="0.289"', 'build="0.290"')
        )
        self.platform.mame_version = "0.290"
        self.platform.save(update_fields=["mame_version"])
        updated = sync_platform_dat(self.platform)
        self.assertEqual(updated["status"], "updated")
        dat_file.refresh_from_db()
        self.assertEqual(dat_file.version, "0.290")
        self.assertEqual(dat_file.machines.count(), 3)
        from apps.dats.mame_source import cached_mame_dat_path

        self.assertTrue(cached_mame_dat_path("0.289").exists())
        self.assertTrue(cached_mame_dat_path("0.290").exists())
        self.assertEqual(
            dat_file.source_url, progetto_snaps_package_url("0.290")
        )

    def test_sync_requires_a_pinned_version(self):
        self.platform.mame_version = ""
        self.platform.save(update_fields=["mame_version"])
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "error")
        self.assertIn("MAME version", result["error"])
        self.assertFalse(DatFile.objects.filter(platform=self.platform).exists())

    def test_manual_source_is_preserved_not_overwritten(self):
        source = Path(self.tmp.name) / "manual.xml"
        source.write_text(MAME_PACMAN_LISTXML, encoding="utf-8")
        import_dat_file(
            self.platform, source, source=DatFile.Source.MANUAL
        )
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_dat_source, "manual")
        self.assertEqual(self.platform.mame_version, "0.289")
        dat_file = DatFile.objects.get(platform=self.platform, is_primary=True)
        result = sync_platform_dat(self.platform)
        self.assertEqual(result["status"], "manual")
        self.assertEqual(result["entries"], dat_file.entry_count)

    def test_preview_and_apply_version_reports_impact_and_keeps_files(self):
        from apps.dats.mame_source import cached_mame_dat_path
        from apps.dats.sync import apply_mame_version, preview_mame_update

        self._seed_cache("0.289", MAME_PACMAN_LISTXML)
        sync_platform_dat(self.platform)
        self._seed_cache(
            "0.290", MAME_GALAGA_LISTXML.replace('build="0.289"', 'build="0.290"')
        )

        preview = preview_mame_update(self.platform, "0.290", "split")
        self.assertEqual(preview["current_version"], "0.289")
        self.assertEqual(preview["version"], "0.290")
        self.assertEqual(preview["current_layout"], "non-merged")
        self.assertEqual(preview["layout"], "split")
        self.assertTrue(preview["version_changed"])
        self.assertTrue(preview["layout_changed"])
        self.assertIn("galaga", preview["added_machines"])
        self.assertIn("pacman", preview["removed_machines"])
        self.assertGreater(preview["added_count"], 0)
        self.assertGreater(preview["removed_count"], 0)
        self.assertEqual(preview["library_files"], 0)

        applied = apply_mame_version(self.platform, "0.290", "split")
        self.assertEqual(applied["version"], "0.290")
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_version, "0.290")
        self.assertEqual(self.platform.set_layout, "split")
        dat_file = DatFile.objects.get(platform=self.platform, is_primary=True)
        self.assertEqual(dat_file.version, "0.290")
        self.assertTrue(cached_mame_dat_path("0.289").exists())
        self.assertTrue(cached_mame_dat_path("0.290").exists())

    @patch("apps.dats.sync.stream_url_to_file")
    def test_import_from_custom_url_caches_and_syncs_conditionally(
        self, stream
    ):
        import hashlib

        from apps.dats.mame_source import cached_mame_dat_path
        from apps.dats.sync import import_dat_from_url

        def fake_stream(url, destination, **kwargs):
            payload = MAME_GALAGA_LISTXML.encode()
            Path(destination).write_bytes(payload)
            return {
                "not_modified": False,
                "path": Path(destination),
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "etag": '"custom"',
                "last_modified": "Wed, 01 Jan 2026 00:00:00 GMT",
            }

        stream.side_effect = fake_stream
        url = "https://example.com/MAME.xml"
        result = import_dat_from_url(self.platform, url)
        self.assertEqual(result["entries"], len(parse_dat(MAME_GALAGA_LISTXML).entries))
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_dat_source, "url")
        self.assertEqual(self.platform.mame_dat_url, url)
        self.assertEqual(self.platform.mame_version, "0.289")
        dat_file = DatFile.objects.get(platform=self.platform, is_primary=True)
        self.assertEqual(dat_file.source_url, url)
        self.assertEqual(dat_file.etag, '"custom"')
        self.assertTrue(cached_mame_dat_path("0.289").exists())

        stream.side_effect = lambda *args, **kwargs: {
            "not_modified": True,
            "path": Path(args[1]),
            "bytes": 0,
            "sha256": "",
            "etag": '"custom"',
            "last_modified": "Wed, 01 Jan 2026 00:00:00 GMT",
        }
        unchanged = sync_platform_dat(self.platform)
        self.assertEqual(unchanged["status"], "unchanged")
        self.assertEqual(unchanged["entries"], dat_file.entry_count)

    def test_import_mame_xml_command_pins_version_and_layout(self):
        from io import StringIO

        from django.core.management import call_command

        source = Path(self.tmp.name) / "local-mame.xml"
        source.write_text(MAME_PACMAN_LISTXML, encoding="utf-8")
        out = StringIO()
        call_command(
            "import_mame_xml",
            platform="arcade",
            file=str(source),
            mame_version="0.288",
            set_layout="split",
            stdout=out,
        )
        self.platform.refresh_from_db()
        self.assertEqual(self.platform.mame_version, "0.288")
        self.assertEqual(self.platform.set_layout, "split")
        dat_file = DatFile.objects.get(platform=self.platform, is_primary=True)
        self.assertEqual(dat_file.source, DatFile.Source.MAME)
        self.assertEqual(dat_file.machines.count(), 2)
        self.assertIn("imported", out.getvalue())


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

    def test_parse_tdc_doscenter_dat_with_file_entries(self):
        parsed = parse_dat(TDC_DAT)

        self.assertEqual(parsed.name, "The DOS Collection .dat")
        self.assertEqual(parsed.version, "0.24+")
        self.assertEqual(len(parsed.entries), 6)

        first = parsed.entries[0]
        self.assertEqual(
            first.name, "Bubble Bobble (1987)(Taito) [Action].zip"
        )
        self.assertEqual(first.rom_name, "BOB.EXE")
        self.assertEqual(first.size, 100)
        self.assertEqual(first.crc, "AAAAAAAA")
        self.assertFalse(first.is_disk)

        second = parsed.entries[1]
        self.assertEqual(second.name, first.name)
        self.assertEqual(second.rom_name, "DATA.DAT")
        self.assertEqual(second.size, 200)
        self.assertEqual(second.crc, "BBBBBBBB")

        crack = parsed.entries[2]
        self.assertEqual(crack.rom_name, "CRACK.TXT")
        self.assertEqual(crack.crc, "CCCCCCCC")

        # TDC file records are unquoted and may contain spaced names,
        # unbalanced parentheses or literal double quotes.
        self.assertEqual(parsed.entries[3].rom_name, "DUNE.EXE")
        self.assertEqual(parsed.entries[4].rom_name, "(QUEEND1.DAT")
        self.assertEqual(parsed.entries[4].crc, "EEEEEEEE")
        self.assertEqual(parsed.entries[5].rom_name, '# L"sung.txt')
        self.assertEqual(parsed.entries[5].size, 60)

    def test_non_latin_tdc_titles_have_stable_family_keys(self):
        name = (
            "標準臺灣麻將 (Zh) (1986)(The Third Wave Publishing Corp.) "
            "[Strategy, Board].zip"
        )
        title = clean_title(name)
        rules = CatalogueRules(
            group_variants=True,
            group_versions=True,
            priority=("usa",),
        )
        key = family_key(name, "", rules)
        self.assertTrue(key)
        self.assertEqual(key, family_key(title, "", rules))
        self.assertTrue(normalize_release_title(name))

    def test_tdc_noise_filter_matches_non_game_tags(self):
        for name in (
            "Jingle Disk (1985)(ThoughtWare) [Crack].zip",
            "IBM Assistant Series Booklet (1985)(IBM) [Manual].zip",
            "EPLCopy (1988)(IBM) [Documentation].zip",
            "MuPDF for DOS [FW] (2012) [Application] [Docs].zip",
            "COPY II - PC v1.0 (1983)(Central Point) [Utility, Disk].zip",
            "Cheat Codes for 134 PC Games (1994)(REM) [Codes].zip",
            "Cruise for a Corpse (1991)(Erbe) [Walkthrough].zip",
            "4D Sports - Boxing (1991)(EA) [TSR Crack].zip",
            "Some Trainer (1992)(Studio) [Trainer #2].zip",
        ):
            self.assertTrue(is_tdc_noise_name(name), name)
        for name in (
            "Bubble Bobble (1987)(Taito) [Action].zip",
            "Dune II (1992)(Virgin) [Strategy].zip",
            "Microsoft Adventure v1.00 (1981)(IBM) [Adventure].zip",
            "Animation Creation (1983)(IBM) [Educational][!].zip",
            "Game (1990)(Publisher) [Role-Playing (RPG), Sports].zip",
        ):
            self.assertFalse(is_tdc_noise_name(name), name)

        entries = [
            ParsedEntry(name="Game (1990)(Pub) [Action].zip"),
            ParsedEntry(name="Game (1990)(Pub) [Crack].zip"),
        ]
        self.assertEqual(len(filter_tdc_entries(entries)), 1)
        self.assertEqual(len(filter_tdc_entries(entries, enabled=False)), 2)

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

    def test_parse_xml_with_bare_ampersands(self):
        from apps.dats.parsers import parse_dat_file

        malformed = """<?xml version="1.0"?>
<datafile>
  <header><name>Pure DOS DAT</name></header>
  <game name="Gizmos &amp; Gadgets (1993)">
    <description>Gizmos & Gadgets</description>
    <link type="media">https://example.com/?a=1&b=2&#38;c=3</link>
    <rom name="GIZMO.EXE" size="123" crc="AABBCCDD"/>
  </game>
</datafile>
"""
        parsed = parse_dat(malformed)
        self.assertEqual(len(parsed.entries), 1)
        self.assertEqual(parsed.entries[0].name, "Gizmos & Gadgets (1993)")
        self.assertEqual(parsed.entries[0].rom_name, "GIZMO.EXE")

        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "PureDOSDAT.xml"
            path.write_text(malformed, encoding="utf-8")
            file_parsed = parse_dat_file(path)
        self.assertEqual(len(file_parsed.entries), 1)
        self.assertEqual(file_parsed.name, "Pure DOS DAT")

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
            index.lookup_crc("DDDDDDDD").name,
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
        self.assertEqual(
            fourth.match_payload("Cached Game (Europe)").pk, added.pk
        )

    def test_database_index_uses_targeted_queries(self):
        from apps.dats.index import DatIndex
        from apps.dats.models import DatFile, DatGame
        from apps.games.titles import normalize_release_title

        platform = Platform.objects.create(
            name="Targeted Index Platform", slug="targeted-index-platform"
        )
        dat = DatFile.objects.create(
            platform=platform, name="Targeted Index", is_primary=True
        )
        entry = DatGame.objects.create(
            dat=dat,
            name="Solo Game (USA)",
            rom_name="Solo Game (USA).iso",
            crc="AAAAAAAA",
            region="USA",
            size=1234,
        )
        DatGame.objects.create(
            dat=dat,
            name="Solo Game (Europe)",
            rom_name="Solo Game (Europe).iso",
            region="Europe",
            crc="BBBBBBBB",
            size=5678,
        )

        index = DatIndex.for_platform(platform)
        self.assertEqual(index.match_payload("Solo Game (USA)").pk, entry.pk)
        self.assertEqual(
            index.match_payload("renamed", "AAAAAAAA").pk, entry.pk
        )
        self.assertEqual(
            index.lookup_crc("BBBBBBBB").name, "Solo Game (Europe)"
        )
        self.assertEqual(
            index.lookup_crc("AAAAAAAA").name, "Solo Game (USA)"
        )
        self.assertEqual(
            {item.name for item in index.entries_for_game("Solo Game")},
            {"Solo Game (USA)", "Solo Game (Europe)"},
        )
        self.assertEqual(
            {
                item.name
                for item in index.entries_for_title("Solo Game (USA)")
            },
            {"Solo Game (USA)", "Solo Game (Europe)"},
        )
        self.assertEqual(
            index.match_file(
                crc="AAAAAAAA",
                source_name="Solo Game (USA).iso",
                game_title="Solo Game",
                extension=".iso",
            ).pk,
            entry.pk,
        )
        self.assertEqual(
            index.match_for_rename(
                crc="AAAAAAAA",
                release_title=normalize_release_title("Solo Game"),
                region="usa",
                game_title="Solo Game",
            ).pk,
            entry.pk,
        )
        self.assertEqual(
            {item.name for item in index.loose_entries("Solo Game")},
            {"Solo Game (USA)", "Solo Game (Europe)"},
        )
        self.assertTrue(index.has_entries())
        self.assertEqual(index.max_entry_size(), 5678)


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

    def test_deleted_game_is_skipped_on_dat_update_and_restorable(self):
        from apps.games.exclusions import exclude_games

        dat_path = self._write("test.dat", TEXT_DAT)
        import_dat_file(self.platform, dat_path)
        game = Game.objects.get(
            platform=self.platform, title="Chrono Trigger"
        )
        exclude_games([game])
        game.delete()

        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform, title="Chrono Trigger"
            ).exists()
        )

        # A new DAT import must keep respecting the exclusion too.
        import_dat_file(self.platform, self._write("test2.dat", TEXT_DAT))
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform, title="Chrono Trigger"
            ).exists()
        )

        from apps.games.models import ExcludedGame

        ExcludedGame.objects.filter(
            platform=self.platform, title="Chrono Trigger"
        ).delete()
        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 1)
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform, title="Chrono Trigger"
            ).exists()
        )

    def test_deleted_game_is_skipped_without_grouping(self):
        from apps.games.exclusions import exclude_games

        self.platform.group_variants = False
        self.platform.group_game_versions = False
        self.platform.save(
            update_fields=["group_variants", "group_game_versions"]
        )
        import_dat_file(self.platform, self._write("raw.dat", TEXT_DAT))
        game = Game.objects.get(
            platform=self.platform,
            title="Super Mario World (USA)",
        )
        exclude_games([game])
        game.delete()

        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertFalse(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World (USA)",
            ).exists()
        )
        self.assertTrue(
            Game.objects.filter(
                platform=self.platform,
                title="Super Mario World (Japan)",
            ).exists()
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


class DatCatalogueStabilityTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.platform = Platform.objects.get(slug="psx")
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, content):
        path = Path(self.tmp.name) / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_multidisc_catalogue_sync_is_idempotent(self):
        dat = """clrmamepro (
    name "Sony - PlayStation"
    version "1"
)

game (
    name "Final Fantasy VII (USA) (Disc 1)"
    region "USA"
    rom ( name "Final Fantasy VII (USA) (Disc 1).bin" size 1 crc 11111111 )
)

game (
    name "Final Fantasy VII (USA) (Disc 2)"
    region "USA"
    rom ( name "Final Fantasy VII (USA) (Disc 2).bin" size 1 crc 22222222 )
)
"""
        clone_list = json.dumps(
            {
                "variants": [
                    {
                        "group": "Final Fantasy VII (Disc 1)",
                        "titles": [
                            {
                                "searchTerm": (
                                    "Final Fantasy VII (USA) (Disc 1)"
                                )
                            }
                        ],
                    },
                    {
                        "group": "Final Fantasy VII (Disc 2)",
                        "titles": [
                            {
                                "searchTerm": (
                                    "Final Fantasy VII (USA) (Disc 2)"
                                )
                            }
                        ],
                    },
                ]
            }
        )
        result = import_dat_file(
            self.platform,
            self._write("disc.dat", dat),
            clone_list_path=self._write("discs.json", clone_list),
        )
        # Both discs share one logical catalogue game.
        self.assertEqual(result["games_created"], 1)
        self.assertEqual(result["games_removed"], 0)

        first = sync_games_from_dat(self.platform)
        self.assertEqual(first["created"], 0)
        self.assertEqual(first["removed"], 0)

        # A stored title from an older DAT normalization still pairs with its
        # clone-list disc group instead of being deleted and recreated.
        game = Game.objects.get(platform=self.platform)
        game.title = "Final Fantasy VII (USA) (Disc 1)"
        game.save(update_fields=["title"])

        second = sync_games_from_dat(self.platform)
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["removed"], 0)
        game.refresh_from_db()
        self.assertEqual(game.title, "Final Fantasy VII")
        self.assertEqual(game.variant_group, "Final Fantasy VII")
        self.assertEqual(
            Game.objects.filter(platform=self.platform).count(), 1
        )

    def test_revision_and_disc_selection_uses_the_unified_flow(self):
        dat = """clrmamepro (
    name "Sony - PlayStation"
    version "1"
)

game (
    name "Flow Game (USA) (Rev 1) (Disc 1)"
    region "USA"
    rom ( name "Flow Game (USA) (Rev 1) (Disc 1).bin" size 1 crc 11111111 )
)

game (
    name "Flow Game (USA) (Rev 1) (Disc 2)"
    region "USA"
    rom ( name "Flow Game (USA) (Rev 1) (Disc 2).bin" size 1 crc 22222222 )
)

game (
    name "Flow Game (USA) (Rev 3) (Disc 1)"
    region "USA"
    rom ( name "Flow Game (USA) (Rev 3) (Disc 1).bin" size 1 crc 33333333 )
)

game (
    name "Flow Game (USA) (Rev 3) (Disc 2)"
    region "USA"
    rom ( name "Flow Game (USA) (Rev 3) (Disc 2).bin" size 1 crc 44444444 )
)
"""
        import_dat_file(self.platform, self._write("rev.dat", dat))

        game = Game.objects.get(platform=self.platform)
        self.assertEqual(game.title, "Flow Game")
        from apps.dats.index import DatIndex
        from apps.library.parts import expected_part_markers

        index = DatIndex.for_platform(self.platform)
        selected = index.entries_for_game(
            game.title,
            game.variant_group,
            region=game.region,
            selected=True,
        )
        self.assertEqual(
            {entry.name for entry in selected},
            {
                "Flow Game (USA) (Rev 3) (Disc 1)",
                "Flow Game (USA) (Rev 3) (Disc 2)",
            },
        )
        self.assertEqual(
            expected_part_markers(game, index=index), {"disc1", "disc2"}
        )

    def test_disc_content_labels_keep_every_part(self):
        dat = """clrmamepro (
    name "Sony - PlayStation"
    version "1"
)

game (
    name "Rival Schools (USA) (Disc 2) (Evolution Disc)"
    region "USA"
    rom ( name "Rival Schools (USA) (Disc 2).bin" size 1 crc 11111111 )
)

game (
    name "Rival Schools (USA) (Disc 1) (Arcade Disc)"
    region "USA"
    rom ( name "Rival Schools (USA) (Disc 1).bin" size 1 crc 22222222 )
)

game (
    name "Rival Schools (USA) (Proto 1) (Disc 1)"
    region "USA"
    rom ( name "Rival Schools (USA) (Proto 1) (Disc 1).bin" size 1 crc 33333333 )
)
"""
        import_dat_file(self.platform, self._write("rival.dat", dat))

        game = Game.objects.get(platform=self.platform)
        self.assertEqual(game.title, "Rival Schools")
        from apps.dats.index import DatIndex
        from apps.library.parts import expected_part_markers

        index = DatIndex.for_platform(self.platform)
        selected = index.entries_for_game(
            game.title,
            game.variant_group,
            region=game.region,
            selected=True,
        )
        self.assertEqual(
            {entry.name for entry in selected},
            {
                "Rival Schools (USA) (Disc 2) (Evolution Disc)",
                "Rival Schools (USA) (Disc 1) (Arcade Disc)",
            },
        )
        self.assertEqual(
            expected_part_markers(game, index=index), {"disc1", "disc2"}
        )

    def test_missing_part_remains_required_from_another_region(self):
        dat = """clrmamepro (
    name "Sony - PlayStation"
    version "1"
)

game (
    name "Fallback Game (USA) (Disc 1)"
    region "USA"
    rom ( name "Fallback Game (USA) (Disc 1).bin" size 1 crc 11111111 )
)

game (
    name "Fallback Game (Europe) (Disc 2)"
    region "Europe"
    rom ( name "Fallback Game (Europe) (Disc 2).bin" size 1 crc 22222222 )
)
"""
        import_dat_file(self.platform, self._write("fallback.dat", dat))

        game = Game.objects.get(platform=self.platform)
        self.assertEqual(game.title, "Fallback Game")
        self.assertEqual(game.region, Game.Region.USA)
        from apps.library.parts import expected_part_markers

        self.assertEqual(
            expected_part_markers(game), {"disc1", "disc2"}
        )

    def test_legacy_per_part_games_merge_without_losing_files(self):
        from apps.dats.models import DatFile, DatGame
        from apps.library.models import GameFile, RootFolder

        dat_file = DatFile.objects.create(
            platform=self.platform,
            name="Legacy Multidisc",
            is_primary=True,
        )
        for disc, crc in (("1", "11111111"), ("2", "22222222")):
            DatGame.objects.create(
                dat=dat_file,
                name=f"Legacy Game (USA) (Disc {disc})",
                rom_name=f"Legacy Game (USA) (Disc {disc}).bin",
                region="USA",
                crc=crc,
                variant_group=f"Legacy Game (Disc {disc})",
            )
        root = RootFolder.objects.create(
            path=self.tmp.name, platform=self.platform
        )
        games = []
        for disc in ("1", "2"):
            game = Game.objects.create(
                title=f"Legacy Game (USA) (Disc {disc})",
                platform=self.platform,
                region=Game.Region.USA,
                variant_group=f"Legacy Game (Disc {disc})",
            )
            GameFile.objects.create(
                root=root,
                game=game,
                relative_path=f"Legacy Game (USA) (Disc {disc}).bin",
                file_name=f"Legacy Game (USA) (Disc {disc}).bin",
            )
            games.append(game)

        result = sync_games_from_dat(self.platform, dat_file)

        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 1)
        merged = Game.objects.get(platform=self.platform)
        self.assertEqual(merged.title, "Legacy Game")
        self.assertEqual(merged.variant_group, "Legacy Game")
        self.assertEqual(merged.files.count(), 2)

    def test_bubble_bobble_part_two_stays_a_separate_game(self):
        dat = """clrmamepro (
    name "Sony - PlayStation"
    version "1"
)

game (
    name "Bubble Bobble (USA)"
    region "USA"
    rom ( name "Bubble Bobble (USA).bin" size 1 crc 11111111 )
)

game (
    name "Bubble Bobble Part 2 (USA)"
    region "USA"
    rom ( name "Bubble Bobble Part 2 (USA).bin" size 1 crc 22222222 )
)
"""
        import_dat_file(self.platform, self._write("bubble.dat", dat))

        self.assertEqual(
            set(
                Game.objects.filter(platform=self.platform).values_list(
                    "title", flat=True
                )
            ),
            {"Bubble Bobble", "Bubble Bobble Part 2"},
        )
        result = sync_games_from_dat(self.platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)

    def test_multi_region_title_uses_any_region_in_the_priority(self):
        from apps.core.models import AppSetting
        from apps.games.models import Game
        from apps.games.regions import filtered_game_ids, regions_from_title

        settings = AppSetting.get_solo()
        settings.one_game_one_rom_enabled = True
        settings.one_game_one_rom_regions = [
            "spain",
            "europe",
            "usa",
            "world",
        ]
        settings.save(
            update_fields=[
                "one_game_one_rom_enabled",
                "one_game_one_rom_regions",
            ]
        )
        platform = Platform.objects.get(slug="psp")
        platform.group_variants = True
        platform.group_game_versions = True
        platform.use_global_one_game_one_rom = True
        platform.save(
            update_fields=[
                "group_variants",
                "group_game_versions",
                "use_global_one_game_one_rom",
            ]
        )
        dat = """clrmamepro (
    name "Sony - PlayStation Portable (PSX2PSP)"
    version "1"
)

game (
    name "28 Weeks Later (Japan, Europe)"
    rom ( name "28 Weeks Later (Japan, Europe).iso" size 1 crc AAAAAAAA )
)
"""
        self.assertEqual(
            regions_from_title("28 Weeks Later (Japan, Europe)"),
            ["japan", "europe"],
        )
        import_dat_file(platform, self._write("psp.dat", dat))

        game = Game.objects.get(platform=platform)
        self.assertEqual(game.title, "28 Weeks Later")
        self.assertEqual(game.region, Game.Region.EUROPE)
        self.assertIn(game.pk, filtered_game_ids(platform))

        result = sync_games_from_dat(platform)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(Game.objects.filter(platform=platform).count(), 1)


class DatSyncTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.platform = Platform.objects.get(slug="snes")
        override = override_settings(DATA_DIR=self.tmp.name)
        override.enable()
        self.addCleanup(override.disable)

    def tearDown(self):
        self.tmp.cleanup()

    def test_replace_entries_chunks_without_delete_signals(self):
        dat = DatFile.objects.create(
            platform=self.platform, name="Chunked DAT", is_primary=True
        )
        DatGame.objects.bulk_create(
            [
                DatGame(
                    dat=dat, name=f"Old {index}", rom_name=f"old{index}.bin"
                )
                for index in range(5)
            ]
        )
        parsed = ParsedDat(
            entries=[
                ParsedEntry(
                    name=f"New {index // 2}",
                    rom_name=f"new{index}.bin",
                    crc=f"{index:08X}",
                )
                for index in range(5)
            ]
        )
        deleted = []

        def receiver(sender, instance, **kwargs):
            deleted.append(instance.pk)

        post_delete.connect(receiver, sender=DatGame, weak=False)
        try:
            with patch("apps.dats.sync.ENTRY_CHANGE_BATCH", 2):
                _replace_entries(dat, parsed, source="tdc")
        finally:
            post_delete.disconnect(receiver, sender=DatGame)

        self.assertEqual(deleted, [])
        self.assertEqual(
            set(
                DatGame.objects.filter(dat=dat).values_list(
                    "rom_name", flat=True
                )
            ),
            {f"new{index}.bin" for index in range(5)},
        )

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

    def test_arcade_uses_versioned_source_and_amstrad_sources_are_available(self):
        # Arcade is no longer downloaded from the consolidated Libretro file;
        # it uses the versioned MAME source in apps.dats.mame_source.
        self.assertIsNone(source_for("arcade"))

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
                "/metadat/gametdb/Nintendo%20-%20Nintendo%20Switch.dat"
            )
        )

        pc88 = source_for("pc-8800-series")
        self.assertIsNotNone(pc88)
        self.assertEqual(pc88.source, "tosec")
        self.assertTrue(pc88.dat_url.endswith("/metadat/tosec/NEC%20-%20PC-88.dat"))

        msx2plus = source_for("msx2plus")
        self.assertIsNotNone(msx2plus)
        self.assertEqual(msx2plus.source, "no-intro")


    def test_psp_minis_and_nintendo_dsi_use_official_no_intro_sources(self):
        minis = source_for("psp-minis")
        self.assertIsNotNone(minis)
        self.assertEqual(minis.source, "no-intro")
        self.assertTrue(minis.is_primary)
        self.assertTrue(
            minis.dat_url.startswith(
                "https://catalogs.retrodistro.com/v1/dat/"
            )
        )
        minis_extras = extra_sources_for("psp-minis")
        self.assertEqual(
            {(source.role, source.label) for source in minis_extras},
            {("extras", "Encrypted (PKG)")},
        )
        self.assertTrue(all(not source.is_primary for source in minis_extras))

        dsi = source_for("nintendo-dsi")
        self.assertIsNotNone(dsi)
        self.assertEqual(dsi.source, "no-intro")
        self.assertTrue(dsi.is_primary)
        self.assertTrue(
            dsi.dat_url.startswith(
                "https://catalogs.retrodistro.com/v1/dat/"
            )
        )
        dsi_extras = extra_sources_for("nintendo-dsi")
        self.assertEqual(
            {(source.role, source.label) for source in dsi_extras},
            {("extras", "Encrypted"), ("digital", "Digital")},
        )
        self.assertTrue(all(not source.is_primary for source in dsi_extras))

    def test_wiiu_uses_redump_disc_source_without_nus_content_extras(self):
        wiiu = source_for("wiiu")
        self.assertIsNotNone(wiiu)
        self.assertEqual(wiiu.source, "redump")
        self.assertTrue(wiiu.is_primary)
        self.assertEqual(
            wiiu.dat_url,
            "https://catalogs.retrodistro.com/v1/dat/"
            "9a57268ec15781b7b343a070b1e67ea8c16f9f0930184a6176fbcb92887b4fb1",
        )
        self.assertEqual(
            wiiu.clone_list_url,
            "https://raw.githubusercontent.com/unexpectedpanda/"
            "retool-clonelists-metadata/main/clonelists/"
            "Nintendo%20-%20Wii%20U%20(Redump).json",
        )
        self.assertEqual(extra_sources_for("wiiu"), [])

    def test_xbox360_uses_redump_disc_source_without_content_extras(self):
        xbox360 = source_for("xbox360")
        self.assertIsNotNone(xbox360)
        self.assertEqual(xbox360.source, "redump")
        self.assertTrue(xbox360.is_primary)
        self.assertEqual(
            xbox360.dat_url,
            "https://catalogs.retrodistro.com/v1/dat/"
            "8a532f918146e3aebeb7043ecad2c293f77af93677b3639dcbd130864a70fcbe",
        )
        self.assertEqual(
            xbox360.clone_list_url,
            "https://raw.githubusercontent.com/unexpectedpanda/"
            "retool-clonelists-metadata/main/clonelists/"
            "Microsoft%20-%20Xbox%20360%20(Redump).json",
        )
        self.assertEqual(extra_sources_for("xbox360"), [])

    def test_switch_uses_current_gametdb_path(self):
        switch = source_for("switch")
        self.assertIsNotNone(switch)
        self.assertEqual(switch.source, "libretro")
        self.assertEqual(
            switch.dat_url,
            "https://raw.githubusercontent.com/libretro/libretro-database/"
            "master/metadat/gametdb/"
            "Nintendo%20-%20Nintendo%20Switch.dat",
        )
        self.assertEqual(extra_sources_for("switch"), [])

    def test_3ds_and_new_3ds_use_official_no_intro_sources(self):
        for slug, primary_sha, extras in [
            (
                "3ds",
                "fef1ced6cfdb482b617c1a52dc81f6ff9062d170735c43496dc0b5bfcd6e8022",
                {("extras", "Encrypted"), ("digital", "Digital")},
            ),
            (
                "new-nintendo-3ds",
                "3e54eb4bf536cac030dfa1e2cac3dfbceac2b9a056dd587d1e5b0fb62eb2958f",
                {("extras", "Encrypted")},
            ),
        ]:
            source = source_for(slug)
            self.assertIsNotNone(source)
            self.assertEqual(source.source, "no-intro")
            self.assertTrue(source.is_primary)
            self.assertTrue(
                source.dat_url.endswith(primary_sha)
            )
            extras_for_slug = extra_sources_for(slug)
            self.assertEqual(
                {(item.role, item.label) for item in extras_for_slug},
                extras,
            )
            self.assertTrue(
                all(not item.is_primary for item in extras_for_slug)
            )
            self.assertTrue(
                all(item.source == "no-intro" for item in extras_for_slug)
            )

    def test_primary_sources_only_target_catalog_platforms(self):
        from apps.platforms.catalog import load_catalog

        catalog_slugs = {entry["slug"] for entry in load_catalog()}
        self.assertLessEqual(set(DAT_SOURCES), catalog_slugs)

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

    def test_dos_sources_default_to_tdc_and_remain_selectable(self):
        dos_platform = Platform.objects.get(slug="dos")
        self.assertEqual(dos_platform.dos_dat_source, "tdc")

        tdc = source_for("dos")
        self.assertIsNotNone(tdc)
        self.assertEqual(tdc.source, "tdc")
        self.assertTrue(tdc.is_primary)
        self.assertEqual(
            tdc.dat_url,
            "http://totaldoscollection.org/nugnugnug/tdc_daily.zip",
        )
        self.assertEqual(extra_sources_for("dos"), [])
        self.assertEqual(source_for("dos", dos_platform).source, "tdc")
        self.assertEqual(extra_sources_for("dos", dos_platform), [])

        dos_platform.dos_dat_source = "puredos"
        puredos = source_for("dos", dos_platform)
        self.assertIsNotNone(puredos)
        self.assertEqual(puredos.source, "puredos")
        self.assertTrue(puredos.is_primary)
        self.assertEqual(
            puredos.dat_url,
            "https://raw.githubusercontent.com/PureDOS/DAT/main/"
            "PureDOSDAT.xml",
        )

        extras = extra_sources_for("dos", dos_platform)
        self.assertTrue(extras)
        self.assertTrue(all(source.source == "puredos" for source in extras))
        self.assertTrue(all(not source.is_primary for source in extras))
        self.assertTrue(
            all(
                source.dat_url.startswith(
                    "https://raw.githubusercontent.com/PureDOS/DAT/main/"
                )
                for source in extras
            )
        )
        self.assertTrue(
            {"Digital variants", "Installation media", "Freeware", "Mods"}
            <= {source.label for source in extras}
        )

        dos_platform.dos_dat_source = "libretro"
        libretro = source_for("dos", dos_platform)
        self.assertIsNotNone(libretro)
        self.assertEqual(libretro.source, "libretro")
        self.assertEqual(
            libretro.dat_url,
            "https://raw.githubusercontent.com/libretro/libretro-database/"
            "master/dat/DOS.dat",
        )
        self.assertEqual(extra_sources_for("dos", dos_platform), [])

    def test_platforms_can_have_extra_dat_sources(self):
        psp = extra_sources_for("psp")
        self.assertTrue(psp)
        self.assertEqual(
            {source.role for source in psp},
            {"digital", "extras", "music", "video"},
        )
        self.assertTrue(all(not source.is_primary for source in psp))

        ps3 = extra_sources_for("ps3")
        self.assertEqual(len(ps3), 1)
        self.assertEqual(ps3[0].role, "digital")
        self.assertEqual(ps3[0].label, "PSN")
        self.assertEqual(ps3[0].source, "no-intro")
        self.assertTrue(
            ps3[0].dat_url.endswith(
                "/metadat/no-intro/Sony%20-%20PlayStation%203%20(PSN).dat"
            )
        )
        self.assertFalse(ps3[0].is_primary)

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

    @patch("apps.dats.sync._request")
    def test_dos_tdc_zip_sync_extracts_dat_and_prunes_stale_extras(
        self, request
    ):
        dos = Platform.objects.get(slug="dos")
        dos.dos_dat_source = "tdc"
        dos.save(update_fields=["dos_dat_source"])
        Game.objects.filter(platform=dos).delete()
        DatFile.objects.filter(platform=dos).delete()

        stale = DatFile.objects.create(
            platform=dos,
            source=DatFile.Source.PUREDOS,
            source_url=(
                "https://raw.githubusercontent.com/PureDOS/DAT/main/"
                "PureDOSDAT_Freeware.xml"
            ),
            role=DatFile.Role.EXTRAS,
            label="Freeware",
            is_primary=False,
            entry_count=1,
        )
        dat_directory = Path(self.tmp.name) / "dats"
        dat_directory.mkdir(parents=True, exist_ok=True)
        stale_path = dat_directory / f"dos.{stale.pk}.dat"
        stale_path.write_text("stale PureDOS catalogue", encoding="utf-8")
        stale.local_path = str(stale_path)
        stale.save(update_fields=["local_path"])

        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("tdc_daily.dat", TDC_DAT)
        request.return_value = {
            "content": archive.getvalue(),
            "etag": '"tdc"',
            "last_modified": "Mon, 28 Dec 2026 00:00:00 GMT",
        }

        result = sync_platform_dat(dos)

        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["entries"], 5)
        dat_file = DatFile.objects.get(platform=dos, is_primary=True)
        self.assertEqual(dat_file.source, DatFile.Source.TDC)
        self.assertEqual(
            dat_file.source_url,
            "http://totaldoscollection.org/nugnugnug/tdc_daily.zip",
        )
        self.assertEqual(dat_file.name, "The DOS Collection .dat")
        self.assertEqual(dat_file.version, "0.24+")
        self.assertEqual(dat_file.entry_count, 5)
        self.assertEqual(
            set(
                DatGame.objects.filter(dat=dat_file).values_list(
                    "rom_name", flat=True
                )
            ),
            {
                "BOB.EXE",
                "DATA.DAT",
                "DUNE.EXE",
                "(QUEEND1.DAT",
                '# L"sung.txt',
            },
        )
        self.assertFalse(
            DatGame.objects.filter(dat=dat_file, rom_name="CRACK.TXT").exists()
        )
        local_path = Path(dat_file.local_path)
        self.assertTrue(local_path.exists())
        self.assertTrue(
            local_path.read_text(encoding="utf-8").startswith("DOSCenter (")
        )
        self.assertFalse(stale_path.exists())
        self.assertFalse(
            DatFile.objects.filter(pk=stale.pk).exists()
        )
        self.assertEqual(Game.objects.filter(platform=dos).count(), 2)
        self.assertTrue(
            Game.objects.filter(
                platform=dos, title="Bubble Bobble"
            ).exists()
        )

        response = {
            "content": archive.getvalue(),
            "etag": '"tdc"',
            "last_modified": "Mon, 28 Dec 2026 00:00:00 GMT",
        }
        request.reset_mock()
        request.return_value = response
        unchanged = sync_platform_dat(dos, force=True)
        self.assertEqual(unchanged["status"], "unchanged")
        self.assertEqual(unchanged["entries"], 5)

        dos.dos_tdc_filter_noise = False
        dos.save(update_fields=["dos_tdc_filter_noise"])
        request.return_value = {
            "content": archive.getvalue(),
            "etag": '"tdc"',
            "last_modified": "Mon, 28 Dec 2026 00:00:00 GMT",
        }
        unfiltered = sync_platform_dat(dos, force=True)
        self.assertEqual(unfiltered["status"], "updated")
        self.assertEqual(unfiltered["entries"], 6)
        dat_file.refresh_from_db()
        self.assertEqual(dat_file.entry_count, 6)
        self.assertTrue(
            DatGame.objects.filter(dat=dat_file, rom_name="CRACK.TXT").exists()
        )

    @patch("apps.dats.sync._request")
    def test_dos_tdc_sync_does_not_churn_non_latin_games(self, request):
        dos = Platform.objects.get(slug="dos")
        dos.dos_dat_source = "tdc"
        dos.save(update_fields=["dos_dat_source"])
        DatFile.objects.filter(platform=dos).delete()
        Game.objects.filter(platform=dos).delete()
        text = TDC_DAT + (
            "\n\ngame (\n"
            "\tname \"標準臺灣麻將 (Zh) (1986)(Publisher) [Strategy].zip\"\n"
            "\tfile ( name MAHJONG.EXE size 10 date 1986/01/01 00:00:00 "
            "crc 1234ABCD )\n)\n"
        )

        def response():
            buffer = io.BytesIO()
            with zipfile.ZipFile(
                buffer, "w", zipfile.ZIP_DEFLATED
            ) as bundle:
                bundle.writestr("tdc_daily.dat", text)
            return {
                "content": buffer.getvalue(),
                "etag": '"v1"',
                "last_modified": "Mon, 28 Dec 2026 00:00:00 GMT",
            }

        request.return_value = response()
        first = sync_platform_dat(dos)
        self.assertEqual(first["status"], "updated")
        self.assertEqual(first["games_created"], 3)
        self.assertTrue(
            Game.objects.filter(
                platform=dos, title__contains="標準臺灣麻將"
            ).exists()
        )

        request.return_value = response()
        second = sync_platform_dat(dos)
        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(second["games_created"], 0)
        self.assertEqual(second["games_removed"], 0)

    @patch("apps.dats.sync._request")
    def test_dos_tdc_incremental_update_touches_only_changed_packages(
        self, request
    ):
        dos = Platform.objects.get(slug="dos")
        dos.dos_dat_source = "tdc"
        dos.save(update_fields=["dos_dat_source"])
        DatFile.objects.filter(platform=dos).delete()
        Game.objects.filter(platform=dos).delete()

        def archive(text):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
                bundle.writestr("tdc_daily.dat", text)
            return buffer.getvalue()

        request.return_value = {
            "content": archive(TDC_DAT),
            "etag": '"v1"',
            "last_modified": "Mon, 28 Dec 2026 00:00:00 GMT",
        }
        first = sync_platform_dat(dos)
        self.assertEqual(first["status"], "updated")
        self.assertEqual(first["entries"], 5)
        dat_file = DatFile.objects.get(platform=dos, is_primary=True)
        bubble_pk = DatGame.objects.get(
            dat=dat_file, rom_name="BOB.EXE"
        ).pk
        dune_pk = DatGame.objects.get(
            dat=dat_file, rom_name="DUNE.EXE"
        ).pk

        updated_text = TDC_DAT_UPDATED.replace(
            "crc DDDDDDDD", "crc ABCDEF01"
        )
        request.return_value = {
            "content": archive(updated_text),
            "etag": '"v2"',
            "last_modified": "Tue, 29 Dec 2026 00:00:00 GMT",
        }
        second = sync_platform_dat(dos)

        self.assertEqual(second["status"], "updated")
        self.assertEqual(second["entries"], 6)
        dat_file.refresh_from_db()
        self.assertEqual(dat_file.entry_count, 6)
        # Unchanged package rows keep their primary keys; changed and added
        # packages are replaced.
        self.assertTrue(
            DatGame.objects.filter(pk=bubble_pk, rom_name="BOB.EXE").exists()
        )
        self.assertFalse(DatGame.objects.filter(pk=dune_pk).exists())
        self.assertTrue(
            DatGame.objects.filter(
                dat=dat_file, rom_name="DUNE.EXE", crc="ABCDEF01"
            ).exists()
        )
        self.assertTrue(
            DatGame.objects.filter(
                dat=dat_file, rom_name="NEW.EXE", name__contains="New TDC Game"
            ).exists()
        )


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
            "Bubble Bobble (Side A)",
        ):
            self.assertIsNotNone(
                index.match_dat_entry(variant), variant
            )
        for variant in (
            "Bubble Bobble (128K)",
            "Bubble Bobble (48K-128K)[a]",
            "Bubble Bobble (128K)[h Hack]",
        ):
            self.assertIsNone(
                index.match_dat_entry(variant), variant
            )

    def test_puredos_names_use_clean_title_and_group_variants(self):
        from apps.games.catalogue import CatalogueRules, family_key
        from apps.games.titles import (
            normalize_loose_title,
            normalize_release_title,
        )

        base = "Monkey Island 2 - LeChuck's Revenge (1992) (Lucasfilm Games).dosz"
        variant = (
            "Monkey Island 2 - LeChuck's Revenge (1992) "
            "(Lucasfilm Games) (Installation, Germany).dosz"
        )
        rules = CatalogueRules(
            group_variants=True,
            group_versions=True,
            priority=("usa", "europe", "world", "japan"),
        )
        self.assertEqual(
            clean_title(base),
            "Monkey Island 2 - LeChuck's Revenge",
        )
        self.assertEqual(
            clean_title(variant, keep_region=True),
            "Monkey Island 2 - LeChuck's Revenge (Germany)",
        )
        self.assertEqual(
            normalize_release_title(base),
            normalize_release_title(variant),
        )
        self.assertEqual(
            normalize_loose_title(base),
            normalize_loose_title(variant),
        )
        self.assertEqual(
            family_key(base, "", rules),
            family_key(variant, "", rules),
        )

    def test_puredos_dat_keeps_every_file_of_a_game(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        override = override_settings(DATA_DIR=tmp.name)
        override.enable()
        self.addCleanup(override.disable)

        platform = Platform.objects.get(slug="dos")
        Game.objects.filter(platform=platform).delete()
        DatFile.objects.filter(platform=platform).delete()
        dat_path = Path(tmp.name) / "PureDOSDAT.xml"
        dat_path.write_text(
            """<?xml version="1.0"?>
<datafile>
  <header>
    <name>Pure DOS DAT</name>
    <version>2026-12-28</version>
  </header>
  <game name="Bubble Bobble (1987) (Taito).dosz">
    <description>Bubble Bobble</description>
    <rom name="BOB.EXE" size="100" crc="AAAAAAAA"/>
    <rom name="DATA.DAT" size="200" crc="BBBBBBBB"/>
  </game>
  <game name="Bubble Bobble (1987) (Taito) (Installation, Germany).dosz">
    <description>Bubble Bobble</description>
    <rom name="INSTALL.EXE" size="300" crc="CCCCCCCC"/>
  </game>
</datafile>
""",
            encoding="utf-8",
        )

        import_dat_file(platform, dat_path, source="puredos")

        games = Game.objects.filter(platform=platform)
        self.assertEqual(games.count(), 1)
        self.assertEqual(games.get().title, "Bubble Bobble")
        dat_file = DatFile.objects.get(platform=platform, is_primary=True)
        self.assertEqual(dat_file.source, DatFile.Source.PUREDOS)
        self.assertEqual(dat_file.entry_count, 3)
        self.assertEqual(
            set(
                DatGame.objects.filter(dat=dat_file).values_list(
                    "rom_name", flat=True
                )
            ),
            {"BOB.EXE", "DATA.DAT", "INSTALL.EXE"},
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

    def test_plain_part_title_is_not_treated_as_a_disc_suffix(self):
        from apps.games.titles import normalize_release_title

        self.assertEqual(
            clean_title("Bubble Bobble Part 2 (USA)"),
            "Bubble Bobble Part 2",
        )
        self.assertNotEqual(
            normalize_release_title("Bubble Bobble Part 2 (USA)"),
            normalize_release_title("Bubble Bobble (USA)"),
        )
        self.assertEqual(
            normalize_release_title("Insert Coins 2 - Side A (USA)"),
            normalize_release_title("Insert Coins 2 (USA)"),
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
