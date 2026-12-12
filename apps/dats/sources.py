"""Known legal DAT sources for the platforms Preservarr manages.

The default download mirror is the public ``libretro/libretro-database``
repository (CC BY-SA 4.0), which republishes No-Intro and Redump DATs.  It uses
plain raw.githubusercontent.com URLs, so conditional requests are cheap and no
account or scraping is required.

Parent/clone groups come from the BSD-licensed Retool clone-list metadata,
which is also public and updated regularly.  When an official No-Intro P/C XML
is imported manually, its own ``cloneof``/``romof`` attributes take precedence.
"""

from __future__ import annotations

from dataclasses import dataclass

LIBRETRO_DAT_BASE = (
    "https://raw.githubusercontent.com/libretro/libretro-database/master/"
)
RETOOL_CLONE_BASE = (
    "https://raw.githubusercontent.com/unexpectedpanda/"
    "retool-clonelists-metadata/main/clonelists/"
)


@dataclass(frozen=True)
class DatSource:
    dat_path: str
    source: str
    clone_list: str = ""

    @property
    def dat_url(self) -> str:
        return LIBRETRO_DAT_BASE + self.dat_path.replace(" ", "%20")

    @property
    def clone_list_url(self) -> str:
        if not self.clone_list:
            return ""
        return RETOOL_CLONE_BASE + self.clone_list.replace(" ", "%20")


def _no_intro(filename: str) -> DatSource:
    return DatSource(
        f"metadat/no-intro/{filename}.dat",
        "no-intro",
        f"{filename} (No-Intro).json",
    )


def _redump(filename: str) -> DatSource:
    return DatSource(
        f"metadat/redump/{filename}.dat",
        "redump",
        f"{filename} (Redump).json",
    )


DAT_SOURCES: dict[str, DatSource] = {
    "nes": _no_intro("Nintendo - Nintendo Entertainment System"),
    "fds": _no_intro("Nintendo - Family Computer Disk System"),
    "snes": _no_intro("Nintendo - Super Nintendo Entertainment System"),
    "n64": _no_intro("Nintendo - Nintendo 64"),
    "ngc": _redump("Nintendo - GameCube"),
    "wii": _redump("Nintendo - Wii"),
    "gb": _no_intro("Nintendo - Game Boy"),
    "gbc": _no_intro("Nintendo - Game Boy Color"),
    "gba": _no_intro("Nintendo - Game Boy Advance"),
    "nds": _no_intro("Nintendo - Nintendo DS"),
    "3ds": _no_intro("Nintendo - Nintendo 3DS"),
    "virtualboy": _no_intro("Nintendo - Virtual Boy"),
    "genesis": _no_intro("Sega - Mega Drive - Genesis"),
    "sega32": _no_intro("Sega - 32X"),
    "segacd": _redump("Sega - Mega-CD - Sega CD"),
    "saturn": _redump("Sega - Saturn"),
    "dc": _redump("Sega - Dreamcast"),
    "gamegear": _no_intro("Sega - Game Gear"),
    "sms": _no_intro("Sega - Master System - Mark III"),
    "sg1000": _no_intro("Sega - SG-1000"),
    "psx": _redump("Sony - PlayStation"),
    "ps2": _redump("Sony - PlayStation 2"),
    "ps3": _redump("Sony - PlayStation 3"),
    "psp": _redump("Sony - PlayStation Portable"),
    "psvita": _no_intro("Sony - PlayStation Vita"),
    "xbox": _redump("Microsoft - Xbox"),
    "xbox360": _redump("Microsoft - Xbox 360"),
    "atari2600": _no_intro("Atari - 2600"),
    "atari5200": _no_intro("Atari - 5200"),
    "atari7800": _no_intro("Atari - 7800"),
    "jaguar": _no_intro("Atari - Jaguar"),
    "lynx": _no_intro("Atari - Lynx"),
    "atari-st": _no_intro("Atari - ST"),
    "atari8bit": _no_intro("Atari - 8-bit Family"),
    "amiga": _no_intro("Commodore - Amiga"),
    "c64": _no_intro("Commodore - 64"),
    "vic-20": _no_intro("Commodore - VIC-20"),
    # Amstrad computers are not published under no-intro; TOSEC keeps them up
    # to date. The PCW has no public DAT, so it relies on manual import.
    "acpc": DatSource("metadat/tosec/Amstrad - CPC.dat", "tosec"),
    "amstrad-gx4000": DatSource(
        "metadat/tosec/Amstrad - GX4000.dat", "tosec"
    ),
    # No-Intro only publishes the "+3" disk subset for this system (about 130
    # entries). TOSEC covers the whole ZX Spectrum library, including tape,
    # 48K/128K and +3 dumps; the title normaliser groups their format tags.
    "zxs": DatSource("metadat/tosec/Sinclair - ZX Spectrum.dat", "tosec"),
    "msx": _no_intro("Microsoft - MSX"),
    "msx2": _no_intro("Microsoft - MSX2"),
    "tg16": _no_intro("NEC - PC Engine - TurboGrafx 16"),
    "supergrafx": _no_intro("NEC - PC Engine SuperGrafx"),
    "turbografx-cd": _redump("NEC - PC Engine CD - TurboGrafx-CD"),
    "3do": _redump("The 3DO Company - 3DO"),
    "philips-cd-i": _redump("Philips - CD-i"),
    "intellivision": _no_intro("Mattel - Intellivision"),
    "colecovision": _no_intro("Coleco - ColecoVision"),
    "wonderswan": _no_intro("Bandai - WonderSwan"),
    "wonderswan-color": _no_intro("Bandai - WonderSwan Color"),
    "neo-geo-pocket": _no_intro("SNK - Neo Geo Pocket"),
    "neo-geo-pocket-color": _no_intro("SNK - Neo Geo Pocket Color"),
    # The libretro mirror publishes a consolidated MAME catalog. It uses the
    # clrmamepro format the parser already understands and provides the ROM
    # hashes needed to verify arcade sets.
    "arcade": DatSource("metadat/mame/MAME.dat", "mame"),
}


def source_for(slug: str) -> DatSource | None:
    return DAT_SOURCES.get(slug)
