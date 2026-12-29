"""Known legal DAT sources for the platforms Preservarr manages.

The default download mirror is the public ``libretro/libretro-database``
repository (CC BY-SA 4.0), which republishes No-Intro and Redump DATs.  It uses
plain raw.githubusercontent.com URLs, so conditional requests are cheap and no
account or scraping is required.

Catalogues that Libretro does not carry (or only carries a stale/mislabeled
copy of) come from the public Retro Distro catalog mirror, which republishes
the official No-Intro DATs.  Its ``/v1/dat/<sha256>`` URLs are immutable
snapshots of the official files.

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
PUREDOS_DAT_BASE = (
    "https://raw.githubusercontent.com/PureDOS/DAT/main/"
)
TDC_DAT_URL = "http://totaldoscollection.org/nugnugnug/tdc_daily.zip"
DOS_DAT_SOURCE_DEFAULT = "tdc"
RETRODISTRO_DAT_BASE = "https://catalogs.retrodistro.com/v1/dat/"


@dataclass(frozen=True)
class DatSource:
    dat_path: str
    source: str
    clone_list: str = ""
    role: str = "primary"
    label: str = ""
    is_primary: bool = True
    base_url: str = LIBRETRO_DAT_BASE

    @property
    def dat_url(self) -> str:
        if "://" in self.dat_path:
            return self.dat_path
        return self.base_url + self.dat_path.replace(" ", "%20")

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


def _tosec(filename: str) -> DatSource:
    return DatSource(f"metadat/tosec/{filename}.dat", "tosec")


def _libretro(filename: str) -> DatSource:
    """DAT maintained directly by the Libretro database repository."""
    return DatSource(f"dat/{filename}.dat", "libretro")


def _gametdb(filename: str) -> DatSource:
    """GameTDB DAT republished under metadat/ by the Libretro database."""
    return DatSource(f"metadat/gametdb/{filename}.dat", "libretro")


def _retrodistro_snapshot(
    checksum: str,
    source: str,
    *,
    role: str = "primary",
    label: str = "",
    is_primary: bool = True,
    clone_list: str = "",
) -> DatSource:
    """Official DAT snapshot from the Retro Distro mirror."""
    return DatSource(
        f"{RETRODISTRO_DAT_BASE}{checksum}",
        source,
        clone_list=clone_list,
        role=role,
        label=label,
        is_primary=is_primary,
    )


def _puredos(
    filename: str,
    *,
    role: str = "primary",
    label: str = "",
    is_primary: bool = True,
) -> DatSource:
    """DAT published by the PureDOS project (multi-file DOS packages)."""
    return DatSource(
        filename,
        "puredos",
        role=role,
        label=label,
        is_primary=is_primary,
        base_url=PUREDOS_DAT_BASE,
    )


def _tdc() -> DatSource:
    """Daily Total DOS Collection archive (DOSCenter text DAT inside a ZIP)."""
    return DatSource(TDC_DAT_URL, "tdc")


_PUREDOS_EXTRA_SOURCES: tuple[DatSource, ...] = (
    _puredos(
        "PureDOSDAT_Variants_Digital.xml",
        role="digital",
        label="Digital variants",
        is_primary=False,
    ),
    _puredos(
        "PureDOSDAT_Variants_Install.xml",
        role="extras",
        label="Installation media",
        is_primary=False,
    ),
    _puredos(
        "PureDOSDAT_Variants_Language.xml",
        role="extras",
        label="Language variants",
        is_primary=False,
    ),
    _puredos(
        "PureDOSDAT_Variants_Misc.xml",
        role="extras",
        label="Misc variants",
        is_primary=False,
    ),
    _puredos(
        "PureDOSDAT_Freeware.xml",
        role="extras",
        label="Freeware",
        is_primary=False,
    ),
    _puredos(
        "PureDOSDAT_Mods.xml",
        role="extras",
        label="Mods",
        is_primary=False,
    ),
    _puredos(
        "PureDOSDAT_Adult.xml",
        role="extras",
        label="Adult",
        is_primary=False,
    ),
)

# Each selectable DOS source owns its primary DAT and optional supplemental
# DATs. Switching the source swaps the whole group, so a catalogue never mixes
# rows from TDC, PureDOS and Libretro.
DOS_DAT_SOURCES: dict[str, tuple[DatSource, tuple[DatSource, ...]]] = {
    "tdc": (_tdc(), ()),
    "puredos": (_puredos("PureDOSDAT.xml"), _PUREDOS_EXTRA_SOURCES),
    "libretro": (_libretro("DOS"), ()),
}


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
    # Official No-Intro 3DS cartridge snapshots (Decrypted as primary). The
    # old Libretro Digital extras were stale and one was assigned to the
    # wrong platform; the official Digital (Deprecated) catalogue still has
    # full playable .3ds/.cia dumps, while the CDN catalogues only have chunks.
    "3ds": _retrodistro_snapshot(
        "fef1ced6cfdb482b617c1a52dc81f6ff9062d170735c43496dc0b5bfcd6e8022",
        "no-intro",
    ),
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
    # Use a current official Redump snapshot. The No-Intro Xbox 360
    # catalogues only contain digital content chunks and title updates, not
    # playable disc or GOD images, so no supplemental sources are mapped.
    "xbox360": _retrodistro_snapshot(
        "8a532f918146e3aebeb7043ecad2c293f77af93677b3639dcbd130864a70fcbe",
        "redump",
        clone_list="Microsoft - Xbox 360 (Redump).json",
    ),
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
    # Arcade uses the versioned MAME ListXML/DAT source in
    # apps.dats.mame_source instead of the old consolidated Libretro file.
    # --- Additional platforms available in the Libretro database ---------
    # No-Intro catalogues.
    "adventure-vision": _no_intro("Entex - Adventure Vision"),
    "arcadia-2001": _no_intro("Emerson - Arcadia 2001"),
    "arduboy": _no_intro("Arduboy Inc - Arduboy"),
    "pocket-challenge-v2": _no_intro("Benesse - Pocket Challenge V2"),
    "casio-loopy": _no_intro("Casio - Loopy"),
    "casio-pv-1000": _no_intro("Casio - PV-1000"),
    "c-plus-4": _no_intro("Commodore - Plus-4"),
    "creativision": _no_intro("VTech - CreatiVision"),
    "epoch-super-cassette-vision": _no_intro("Epoch - Super Cassette Vision"),
    "fairchild-channel-f": _no_intro("Fairchild - Channel F"),
    "super-acan": _no_intro("Funtech - Super Acan"),
    "game-dot-com": _no_intro("Tiger - Game.com"),
    "gp32": _no_intro("GamePark - GP32"),
    "hartung": _no_intro("Hartung - Game Master"),
    "interton-vc-4000": _no_intro("Interton - VC 4000"),
    "vc-4000": _no_intro("Interton - VC 4000"),
    "leapster": _no_intro("LeapFrog - Leapster Learning Game System"),
    "odyssey-2": _no_intro("Magnavox - Odyssey2"),
    "palm-os": _no_intro("Mobile - Palm OS"),
    "64dd": _no_intro("Nintendo - Nintendo 64DD"),
    # Libretro's "Nintendo - Nintendo DSi" file is actually the old
    # DSiWare (Digital) catalogue. Use the official DSi cartridge DAT as the
    # primary source and keep Digital and Encrypted as supplemental sources.
    "nintendo-dsi": _retrodistro_snapshot(
        "ed51ae1a534e96a5d600a10b638acc0cb0e782691192b2d003e941f72fa0bfa2",
        "no-intro",
    ),
    "new-nintendo-3ds": _retrodistro_snapshot(
        "3e54eb4bf536cac030dfa1e2cac3dfbceac2b9a056dd587d1e5b0fb62eb2958f",
        "no-intro",
    ),
    "satellaview": _no_intro("Nintendo - Satellaview"),
    "sufami-turbo": _no_intro("Nintendo - Sufami Turbo"),
    "pokemon-mini": _no_intro("Nintendo - Pokemon Mini"),
    "rca-studio-ii": _no_intro("RCA - Studio II"),
    "beena": _no_intro("Sega - Beena"),
    "advanced-pico-beena": _no_intro("Sega - Beena"),
    "sega-pico": _no_intro("Sega - PICO"),
    "sc3000": _no_intro("Sega - SG-1000"),
    "x1": _no_intro("Sharp - X1"),
    "sharp-x68000": _no_intro("Sharp - X68000"),
    "vectrex": _no_intro("GCE - Vectrex"),
    "vsmile": _no_intro("VTech - V.Smile"),
    "supervision": _no_intro("Watara - Supervision"),
    "videopac-g7400": _no_intro("Philips - Videopac+"),
    "atari800": _no_intro("Atari - 8-bit Family"),
    "atari-xegs": _no_intro("Atari - 8-bit Family"),
    # RomM exposes the Japanese names as separate platforms; the No-Intro
    # catalogues include their Japanese releases.
    "famicom": _no_intro("Nintendo - Nintendo Entertainment System"),
    "sfam": _no_intro("Nintendo - Super Nintendo Entertainment System"),
    # Redump catalogues.
    "fm-towns": _redump("Fujitsu - FM Towns"),
    "pc-9800-series": _redump("NEC - PC-98"),
    "pc-fx": _redump("NEC - PC-FX"),
    "neo-geo-cd": _redump("SNK - Neo Geo CD"),
    "atari-jaguar-cd": _redump("Atari - Jaguar CD"),
    "amiga-cd32": _redump("Commodore - CD32"),
    "commodore-cdtv": _redump("Commodore - CDTV"),
    # TOSEC catalogues.
    "appleii": _tosec("Apple - II"),
    "cpet": _tosec("Commodore - PET"),
    "epoch-cassette-vision": _tosec("Epoch - Cassette Vision"),
    "spectravideo": _tosec("Spectravideo - SVI-318 - SVI-328"),
    "thomson-mo5": _tosec("Thomson - MOTO"),
    "thomson-to": _tosec("Thomson - MOTO"),
    "pc-8800-series": _tosec("NEC - PC-88"),
    # MSX2+ is backward-compatible with MSX2; Libretro has no separate
    # MSX2+ catalogue.
    "msx2plus": _no_intro("Microsoft - MSX2"),
    # DATs maintained directly by the Libretro database.
    "zx81": _libretro("Sinclair - ZX 81"),
    "enterprise": _libretro("Enterprise - 128"),
    # DOS defaults to the broad Total DOS Collection (TDC) daily DAT.
    # PureDOS and Libretro remain selectable per platform through
    # Platform.dos_dat_source and DOS_DAT_SOURCES.
    "dos": DOS_DAT_SOURCES[DOS_DAT_SOURCE_DEFAULT][0],
    "uzebox": _libretro("Uzebox"),
    # Libretro's PlayStation Minis DAT is a one-entry stub; the official
    # No-Intro Minis catalogue covers the full PSN Minis library.
    "psp-minis": _retrodistro_snapshot(
        "b9ef68ecfca57fe58c33bfd132791e81cec9388ef4ff0ceb92551d733f4ea3e6",
        "no-intro",
    ),
    # No-Intro's Switch catalogues are login-only and partial. GameTDB is the
    # public catalogue of playable cartridge dumps (.xci); it now lives under
    # metadat/gametdb in the Libretro database repository.
    "switch": _gametdb("Nintendo - Nintendo Switch"),
    # Libretro only had a GameTDB file here (now moved and mostly hashless
    # WUA names). Use the official Redump Wii U disc DAT instead: it has
    # hashes for every playable full-disc ISO image. The old Digital/NUS
    # supplemental DAT lists content chunks, not playable games, so it is not
    # mapped.
    "wiiu": _retrodistro_snapshot(
        "9a57268ec15781b7b343a070b1e67ea8c16f9f0930184a6176fbcb92887b4fb1",
        "redump",
        clone_list="Nintendo - Wii U (Redump).json",
    ),
    "neogeomvs": _libretro("SNK - Neo Geo"),
}


EXTRA_DAT_SOURCES: dict[str, list[DatSource]] = {
    "nds": [
        DatSource(
            "metadat/no-intro/Nintendo - Nintendo DS (Download Play).dat",
            "no-intro",
            role="extras",
            label="Download Play",
            is_primary=False,
        )
    ],
    "nintendo-dsi": [
        _retrodistro_snapshot(
            "4ec702836a24f5038278c5d8cc283a4f1276c1eed5f2bffa333196c1f04239d3",
            "no-intro",
            role="extras",
            label="Encrypted",
            is_primary=False,
        ),
        _retrodistro_snapshot(
            "081123b3d4ccf760b22bfe95240717443a99db5ecc83d020b0a81fc1895b47e7",
            "no-intro",
            role="digital",
            label="Digital",
            is_primary=False,
            clone_list="Nintendo - Nintendo DSi (No-Intro).json",
        ),
    ],
    "3ds": [
        _retrodistro_snapshot(
            "9f1fd44dfa1fd967eff05e46803f9eaaf38d99c9a5830ff2b078bbee239197a3",
            "no-intro",
            role="extras",
            label="Encrypted",
            is_primary=False,
        ),
        _retrodistro_snapshot(
            "7660c3be977a2cb5a837b4e146341b616202cb74910f47a3d5f15c9f37c3d170",
            "no-intro",
            role="digital",
            label="Digital",
            is_primary=False,
        ),
    ],
    # New 3DS Digital (Deprecated) is not mapped: 107 of its 124 games only
    # have non-playable TMD/content-chunk entries, with just 17 full
    # .cia/.3ds files.
    "new-nintendo-3ds": [
        _retrodistro_snapshot(
            "30433fb356f89af6e17a6bdd9b7ddd44bea4c4df448eccdf1975bea427e0f5ae",
            "no-intro",
            role="extras",
            label="Encrypted",
            is_primary=False,
        ),
    ],
    "wii": [
        DatSource(
            "metadat/no-intro/Nintendo - Wii (Digital).dat",
            "no-intro",
            role="digital",
            label="Digital",
            is_primary=False,
        )
    ],
    "psp-minis": [
        _retrodistro_snapshot(
            "1e5b0fc940088d533a9c9f7ca98406841ae4675cdb692bd524ca7a3c95860fb4",
            "no-intro",
            role="extras",
            label="Encrypted (PKG)",
            is_primary=False,
        )
    ],
    "ps3": [
        DatSource(
            "metadat/no-intro/Sony - PlayStation 3 (PSN).dat",
            "no-intro",
            role="digital",
            label="PSN",
            is_primary=False,
        )
    ],
    "psp": [
        DatSource(
            "metadat/no-intro/Sony - PlayStation Portable (PSN).dat",
            "no-intro",
            role="digital",
            label="PSN",
            is_primary=False,
        ),
        DatSource(
            "metadat/no-intro/Sony - PlayStation Portable (PSX2PSP).dat",
            "no-intro",
            role="extras",
            label="PSX2PSP",
            is_primary=False,
        ),
        DatSource(
            "metadat/no-intro/Sony - PlayStation Portable (UMD Music).dat",
            "no-intro",
            role="music",
            label="UMD Music",
            is_primary=False,
        ),
        DatSource(
            "metadat/no-intro/Sony - PlayStation Portable (UMD Video).dat",
            "no-intro",
            role="video",
            label="UMD Video",
            is_primary=False,
        ),
    ],
}


def sources_for_platform(platform) -> tuple[DatSource | None, list[DatSource]]:
    """Return the primary and supplemental DATs selected by a platform."""
    slug = getattr(platform, "slug", "")
    if slug == "dos":
        mode = getattr(platform, "dos_dat_source", "") or DOS_DAT_SOURCE_DEFAULT
        primary, extras = DOS_DAT_SOURCES.get(
            mode, DOS_DAT_SOURCES[DOS_DAT_SOURCE_DEFAULT]
        )
        return primary, list(extras)
    return DAT_SOURCES.get(slug), list(EXTRA_DAT_SOURCES.get(slug, []))


def source_for(slug: str, platform=None) -> DatSource | None:
    """Return the primary DAT for a platform slug and optional instance.

    Without ``platform`` the static default is returned (TDC for DOS). Callers
    that already have a ``Platform`` must pass it so a per-platform DOS source
    selection is honoured.
    """
    if platform is not None:
        return sources_for_platform(platform)[0]
    if slug == "dos":
        return DOS_DAT_SOURCES[DOS_DAT_SOURCE_DEFAULT][0]
    return DAT_SOURCES.get(slug)


def extra_sources_for(slug: str, platform=None) -> list[DatSource]:
    """Return supplemental DATs for a platform's currently selected source."""
    if platform is not None:
        return sources_for_platform(platform)[1]
    if slug == "dos":
        return list(DOS_DAT_SOURCES[DOS_DAT_SOURCE_DEFAULT][1])
    return list(EXTRA_DAT_SOURCES.get(slug, []))


def known_sources() -> list[DatSource]:
    """Every DAT source Preservarr can request, including DOS alternatives."""
    unique: dict[str, DatSource] = {}
    for source in DAT_SOURCES.values():
        unique.setdefault(source.dat_url, source)
    for extras in EXTRA_DAT_SOURCES.values():
        for source in extras:
            unique.setdefault(source.dat_url, source)
    for primary, extras in DOS_DAT_SOURCES.values():
        unique.setdefault(primary.dat_url, primary)
        for source in extras:
            unique.setdefault(source.dat_url, source)
    return list(unique.values())
