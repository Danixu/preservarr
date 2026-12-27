# Plataformas y emulación en PC

Resumen del catálogo de presets de Preservarr (339 plataformas) orientado a saber **cuáles se pueden emular en PC**, cómo se clasifican y qué emulador o core usar como referencia.

> Nota: la emulación evoluciona y depende del juego concreto. La clasificación es orientativa: una plataforma puede tener un emulador funcional pero no cubrir todo su catálogo, o depender de MAME para casos concretos. Esta lista se refiere al catálogo incluido en Preservarr tras retirar las plataformas no relacionadas con la emulación.

## Criterios de clasificación

| Categoría | Significado |
|---|---|
| **Emulación madura** | Emulador recomendado y mantenido en PC; el catálogo principal suele funcionar sin problemas. |
| **Emulación funcional o parcial** | Existe emulación en PC, pero es parcial, experimental o menos cómoda (compatibilidad variable, controles especiales, pocos juegos). |
| **Arcade / sistema MAME** | Placa o sistema arcade; se emula principalmente con MAME/FinalBurn Neo u otro emulador específico de placa. |
| **Solo preservación o experimental** | Preservación o emulación experimental/MAME parcial; no es una opción práctica para jugar una colección completa. |

## Resumen

| Categoría | Plataformas |
|---|---:|
| Emulación madura | 76 |
| Emulación funcional o parcial | 141 |
| Arcade / sistema MAME | 13 |
| Solo preservación o experimental | 109 |
| **Total** | **339** |

## Recomendaciones rápidas por familia

- **Nintendo**: Mesen/FCEUX/Nestopia para NES/Famicom; bsnes/Snes9x para SNES/Super Famicom; Dolphin para GameCube/Wii; mGBA para GBA; SameBoy/Gambatte para Game Boy/Color; melonDS/DeSmuME para NDS; Citra/Lime3DS/Azahar para 3DS; Cemu para Wii U; PPSSPP para PSP; Vita3K para PS Vita. N64 usa Mupen64Plus/Project64; GameCube/Wii comparten Dolphin.
- **Sega**: Genesis Plus GX/BlastEm para Mega Drive/Genesis, Master System, Game Gear, SG-1000 y Sega CD/32X; Mednafen/Kronos para Saturn; Flycast/Redream para Dreamcast; MAME para placas arcade y periféricos.
- **Sony**: DuckStation para PS1; PCSX2 para PS2; RPCS3 para PS3; PPSSPP para PSP; Vita3K para Vita; shadPS4 para PS4 es experimental; PS5 no tiene emulador práctico.
- **Microsoft**: xemu/Cxbx-Reloaded para Xbox; Xenia para Xbox 360; Xbox One/Series no tienen emulación práctica.
- **Commodore/Amiga/Atari**: VICE para Commodore 8 bits; FS-UAE/WinUAE para Amiga; Hatari para Atari ST; Altirra/Atari800 para Atari 8 bits; Stella para 2600; A7800 para 7800.
- **Microordenadores**: MAME es el comodín para muchísimos equipos de los 70/80; para los más populares hay emuladores específicos (openMSX, AppleWin, b-em/BeebEm, XRoar, sdltrs, Fuse, EightyOne, Neko Project, Tsugaru...).
- **Arcade**: MAME y FinalBurn Neo son la base; para placas concretas hay emuladores especializados (Supermodel para Model 3, Model 2 Emulator, etc.).
- **Calculadoras, chips Pong y equipos muy oscuros**: MAME parcial o directamente no hay emulación práctica; se consideran preservación/experimental.

## Plataformas con emulación madura en PC

Emuladores habituales y recomendados.

| Plataforma | Slug | Emulador(es) / soporte | Notas |
|---|---|---|---|
| 3DO Interactive Multiplayer | `3do` | RetroArch (Opera) / 4DO / MAME | Emulación madura mediante Opera/4DO. |
| 8-Bit Productions Commander X16 | `commander-x16` | x16emu / Commander X16 emulator | Emulación práctica y mantenida en PC. |
| Acorn Archimedes | `acorn-archimedes` | Arculator / RPCEmu / MAME | Emulación práctica y mantenida en PC. |
| Acorn Electron | `acorn-electron` | ElectronEm / MAME | Emulación práctica y mantenida en PC. |
| Amiga | `amiga` | FS-UAE / WinUAE / PUAE | Emulación práctica y mantenida en PC. |
| Amiga CD32 | `amiga-cd32` | FS-UAE / WinUAE / MAME | Emulación práctica y mantenida en PC. |
| Amstrad CPC | `acpc` | RetroArch (Caprice32) / Caprice32 | Emulación práctica y mantenida en PC. |
| Apple II | `appleii` | AppleWin / MAME | Emulación práctica y mantenida en PC. |
| Apple IIGS | `apple-iigs` | KEGS / GSplus / MAME | Emulación práctica y mantenida en PC. |
| Atari 2600 | `atari2600` | Stella | Emulación práctica y mantenida en PC. |
| Atari 5200 | `atari5200` | Altirra / Atari800 | Emulación práctica y mantenida en PC. |
| Atari 7800 | `atari7800` | A7800 / BupSystem | Emulación práctica y mantenida en PC. |
| Atari 8-bit | `atari8bit` | Altirra / Atari800 | Emulación práctica y mantenida en PC. |
| Atari 800 | `atari800` | Altirra / Atari800 | Emulación práctica y mantenida en PC. |
| Atari Lynx | `lynx` | Handy / Mednafen / MAME | Emulación práctica y mantenida en PC. |
| Atari ST/STE | `atari-st` | Hatari | Emulación práctica y mantenida en PC. |
| Atari XEGS | `atari-xegs` | Altirra / Atari800 / MAME | Emulación práctica y mantenida en PC. |
| BBC Microcomputer System | `bbcmicro` | b-em / BeebEm / MAME | Emulación práctica y mantenida en PC. |
| ColecoVision | `colecovision` | ColEm / CoolCV / MAME | Emulación práctica y mantenida en PC. |
| Commodore 128 | `c128` | VICE | Emulación práctica y mantenida en PC. |
| Commodore 16 | `c16` | VICE | Emulación práctica y mantenida en PC. |
| Commodore C64/128/MAX | `c64` | VICE | Emulación práctica y mantenida en PC. |
| Commodore PET | `cpet` | VICE | Emulación práctica y mantenida en PC. |
| Commodore Plus/4 | `c-plus-4` | VICE | Emulación práctica y mantenida en PC. |
| Commodore VIC-20 | `vic-20` | VICE | Emulación práctica y mantenida en PC. |
| CP/M | `cpm` | DOSBox / emuladores de CP/M | Sistema operativo; sus programas se ejecutan en emuladores de CP/M o DOSBox. |
| DOS | `dos` | DOSBox / DOSBox-X | MS-DOS se ejecuta en DOSBox/DOSBox-X. |
| Dragon 32/64 | `dragon-32-slash-64` | XRoar / MAME | Emulación práctica y mantenida en PC. |
| Dreamcast | `dc` | Flycast / Redream / Demul | Emulación práctica y mantenida en PC. |
| Family Computer | `famicom` | Mesen / FCEUX / Nestopia | Familia japonesa de NES; se emula con los mismos emuladores que NES. |
| Family Computer Disk System | `fds` | Mesen / FCEUX / Nestopia | Emulación práctica y mantenida en PC. |
| Game & Watch | `g-and-w` | MAME / RetroArch | Emulación práctica y mantenida en PC. |
| Game Boy | `gb` | SameBoy / Gambatte / mGBA | Emulación práctica y mantenida en PC. |
| Game Boy Advance | `gba` | mGBA | Emulación práctica y mantenida en PC. |
| Game Boy Color | `gbc` | SameBoy / Gambatte | Emulación práctica y mantenida en PC. |
| Intellivision | `intellivision` | jzIntv / FreeIntv / MAME | Emulación práctica y mantenida en PC. |
| MSX | `msx` | openMSX / blueMSX | Emulación práctica y mantenida en PC. |
| MSX2 | `msx2` | openMSX / blueMSX | Emulación práctica y mantenida en PC. |
| Neo Geo AES | `neogeoaes` | MAME / FinalBurn Neo | Emulación práctica y mantenida en PC. |
| Neo Geo CD | `neo-geo-cd` | MAME / NeoCD | Emulación práctica y mantenida en PC. |
| Neo Geo MVS | `neogeomvs` | MAME / FinalBurn Neo | Emulación práctica y mantenida en PC. |
| Neo Geo Pocket | `neo-geo-pocket` | Mednafen / NeoPop | Emulación práctica y mantenida en PC. |
| Neo Geo Pocket Color | `neo-geo-pocket-color` | Mednafen / NeoPop | Emulación práctica y mantenida en PC. |
| New Nintendo 3DS | `new-nintendo-3ds` | Citra / Lime3DS / Azahar | Citra/Lime3DS/Azahar; soporte parcial de funciones New 3DS. |
| Nintendo 3DS | `3ds` | Citra / Lime3DS / Azahar | Citra y continuaciones; emulación madura. |
| Nintendo 64 | `n64` | Mupen64Plus / Project64 / RetroArch | Emulación práctica y mantenida en PC. |
| Nintendo DS | `nds` | melonDS / DeSmuME | Emulación práctica y mantenida en PC. |
| Nintendo Entertainment System | `nes` | Mesen / FCEUX / Nestopia | Emulación práctica y mantenida en PC. |
| Nintendo GameCube | `ngc` | Dolphin | Emulación práctica y mantenida en PC. |
| PC Booter | `pc-booter` | DOSBox / DOSBox-X | Emulación práctica y mantenida en PC. |
| PC Engine SuperGrafx | `supergrafx` | Mednafen / Mesen | Emulación práctica y mantenida en PC. |
| Philips CD-i | `philips-cd-i` | MAME | Emulación práctica y mantenida en PC. |
| PlayStation | `psx` | DuckStation / Mednafen | Emulación práctica y mantenida en PC. |
| PlayStation 2 | `ps2` | PCSX2 | Emulación práctica y mantenida en PC. |
| PlayStation 3 | `ps3` | RPCS3 | Emulación práctica y mantenida en PC. |
| PlayStation Portable | `psp` | PPSSPP | Emulación práctica y mantenida en PC. |
| Sega 32X | `sega32` | PicoDrive / Genesis Plus GX | Emulación práctica y mantenida en PC. |
| Sega CD | `segacd` | Genesis Plus GX / PicoDrive | Emulación práctica y mantenida en PC. |
| Sega Game Gear | `gamegear` | Genesis Plus GX / Mednafen | Emulación práctica y mantenida en PC. |
| Sega Master System/Mark III | `sms` | Genesis Plus GX / Emulicious / Mednafen | Emulación práctica y mantenida en PC. |
| Sega Mega Drive/Genesis | `genesis` | Genesis Plus GX / BlastEm | Emulación práctica y mantenida en PC. |
| SG-1000 | `sg1000` | Genesis Plus GX / Emulicious / MAME | Emulación práctica y mantenida en PC. |
| Sony PSP Minis | `psp-minis` | PPSSPP | Emulación práctica y mantenida en PC. |
| Super Famicom | `sfam` | bsnes / Snes9x | Super Famicom japonesa; se emula con los mismos emuladores que SNES. |
| Super Nintendo Entertainment System | `snes` | bsnes / Snes9x | Emulación práctica y mantenida en PC. |
| SwanCrystal | `swancrystal` | Mednafen / MAME | Emulación práctica y mantenida en PC. |
| TI-99/4A | `ti-994a` | MAME / Classic99 | Emulación práctica y mantenida en PC. |
| TurboGrafx-16/PC Engine | `tg16` | Mednafen / Mesen | Emulación práctica y mantenida en PC. |
| Turbografx-16/PC Engine CD | `turbografx-cd` | Mednafen / MAME | Emulación práctica y mantenida en PC. |
| Virtual Boy | `virtualboy` | Mednafen / Beetle Virtual Boy | Emulación práctica y mantenida en PC. |
| Wii | `wii` | Dolphin | Emulación práctica y mantenida en PC. |
| Wii U | `wiiu` | Cemu | Cemu soporta gran parte del catálogo. |
| WonderSwan | `wonderswan` | Mednafen / MAME | Emulación práctica y mantenida en PC. |
| WonderSwan Color | `wonderswan-color` | Mednafen / MAME | Emulación práctica y mantenida en PC. |
| Xbox 360 | `xbox360` | Xenia | Xenia; compatibilidad variable según juego. |
| ZX Spectrum | `zxs` | Fuse / RetroArch | Emulación práctica y mantenida en PC. |

## Plataformas con emulación funcional o parcial

Existe emulador en PC, pero con limitaciones o menor comodidad.

| Plataforma | Slug | Emulador(es) / soporte | Notas |
|---|---|---|---|
| 1292 Advanced Programmable Video System | `1292-advanced-programmable-video-system` | MAME / emulador parcial | Consola de cartuchos de los 70; MAME parcial. |
| ABC 80 | `abc-80` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Advanced Pico Beena | `advanced-pico-beena` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Adventure Vision | `adventure-vision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Alice 32/90 | `alice-3290` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Amiga CD | `amiga-cd` | FS-UAE / WinUAE / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Amstrad GX4000 | `amstrad-gx4000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Amstrad PCW | `amstrad-pcw` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| APF MP1000/Imagination Machine | `apf` | MAME / emulador parcial | APF MP1000/Imagination Machine; MAME parcial. |
| Apogee BK-01 | `bk-01` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Arcadia 2001 | `arcadia-2001` | MAME / emulador parcial | Consola de cartuchos; MAME parcial. |
| Arduboy | `arduboy` | Ardens / emulador Arduboy | Microcontrolador Arduino; se usa emulador oficial/Ardens o hardware. |
| Atari Jaguar | `jaguar` | BigPEmu / Virtual Jaguar / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Atari Jaguar CD | `atari-jaguar-cd` | BigPEmu / MAME | BigPEmu y MAME; soporte funcional. |
| Bally Astrocade | `astrocade` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Camputers Lynx | `camputers-lynx` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Casio CFX-9850 | `casio-cfx-9850` | MAME / emulador parcial | Calculadora gráfica; MAME/emuladores parciales. |
| Casio Loopy | `casio-loopy` | MAME / emulador parcial | Consola Casio; MAME parcial. |
| Casio PV-1000 | `casio-pv-1000` | MAME / emulador parcial | Consola de cartuchos Casio; MAME parcial. |
| Casio PV-2000 | `casio-pv-2000` | MAME / emulador parcial | Ordenador basado en PV-1000; MAME parcial. |
| Coleco Adam | `colecoadam` | MAME / ADAMEm | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Colour Genie | `colour-genie` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Commodore CDTV | `commodore-cdtv` | FS-UAE / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Compucolor I | `compucolor-i` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Compucolor II | `compucolor-ii` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| CreatiVision | `creativision` | MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Cybervision | `cybervision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Enterprise | `enterprise` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Epoch Cassette Vision | `epoch-cassette-vision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Epoch Game Pocket Computer | `epoch-game-pocket-computer` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Epoch Super Cassette Vision | `epoch-super-cassette-vision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Exelvision | `exelvision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Exidy Sorcerer | `exidy-sorcerer` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Fairchild Channel F | `fairchild-channel-f` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| FM Towns | `fm-towns` | Tsugaru / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| FM-7 | `fm-7` | MAME / XM7 | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Galaksija | `galaksija` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Gamate | `gamate` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Game.com | `game-dot-com` | MAME | MAME con soporte parcial. |
| Gizmondo | `gizmondo` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| GP2X | `gp2x` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| GP2X Wiz | `gp2x-wiz` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| GP32 | `gp32` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Heath/Zenith H8/H89 | `heathzenith` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Heathkit H11 | `heathkit-h11` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| HP 2100 | `hp2100` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| HP Programmable Calculator | `hp-programmable-calculator` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| IBM 5100 | `ibm-5100` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| IBM PCjr | `pc-jr` | MAME / DOSBox-X | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Imlac PDS-1 | `imlac-pds1` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Interact Model One | `interact-model-one` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Interton VC 4000 | `interton-vc-4000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Interton Video 2000 | `interton-video-2000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Jupiter Ace | `jupiter-ace` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| KIM-1 | `kim-1` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| LaserActive | `laseractive` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Matsushita/Panasonic JR | `matsushitapanasonic-jr` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Mega Duck/Cougar Boy | `mega-duck-slash-cougar-boy` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Memotech MTX | `memotech-mtx` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Memotech MTX512 | `mtx512` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Microbee | `microbee` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Microsoft MSX2+ | `msx2plus` | openMSX / blueMSX | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Microvision | `microvision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| MSX Turbo R | `msx-turbo` | openMSX | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Nascom | `nascom` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| NEC PC-6000 Series | `nec-pc-6000-series` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| NewBrain | `newbrain` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Newton | `newton` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Nintendo DSi | `nintendo-dsi` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Nintendo Switch | `switch` | Ryujinx/Eden/Citron (experimental) | Emuladores activos/comunitarios (Ryujinx y forks); estado experimental/legalmente sensible. |
| Orao | `orao` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Othello Multivision | `multivision` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Palm OS | `palm-os` | MAME / emulador parcial | Emuladores parciales (POSE/MAME); compatibilidad variable. |
| Palmtex | `palmtex` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| PC-50X Family | `pc-50x-family` | MAME / emulador parcial | Familia de consolas Pong; MAME parcial. |
| PC-8800 Series | `pc-8800-series` | MAME / Neko Project | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| PC-9800 Series | `pc-9800-series` | Neko Project II / DOSBox-X / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| PC-FX | `pc-fx` | Mednafen / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Philips VG 5000 | `philips-vg-5000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Pippin | `pippin` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Playdate | `playdate` | Playdate Simulator | Emulador oficial Playdate Simulator para PC. |
| Playdia | `playdia` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| PlayStation 4 | `ps4` | shadPS4 (experimental) | shadPS4 y proyectos experimentales; compatibilidad todavía parcial. |
| PlayStation Vita | `psvita` | Vita3K (experimental) | Vita3K; compatibilidad parcial y en desarrollo. |
| PocketStation | `pocketstation` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Pokitto | `pokitto` | Emulador Pokitto (parcial) | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Pokémon mini | `pokemon-mini` | MAME / Mednafen | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Poly-88 | `poly-88` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| R-Zone | `r-zone` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| RCA Studio II | `rca-studio-ii` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Research Machines 380Z | `research-machines-380z` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| SAM Coupé | `sam-coupe` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Satellaview | `satellaview` | MAME / emuladores SNES | MAME/emuladores SNES con soporte de cartuchos BS-X. |
| Sega Pico | `sega-pico` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sega Saturn | `saturn` | Mednafen / Kronos / Yabause | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sega SC-3000 | `sc3000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sharp X68000 | `sharp-x68000` | MAME / XM6 | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sinclair QL | `sinclair-ql` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sinclair ZX81 | `zx81` | EightyOne / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| SMC-777 | `smc-777` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Socrates | `socrates` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sol-20 | `sol-20` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sord M5 | `sord-m5` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Spectravideo | `spectravideo` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Sufami Turbo | `sufami-turbo` | MAME / emuladores SNES | MAME/emuladores SNES; soporte limitado. |
| Super A'Can | `super-acan` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Super Vision 8000 | `super-vision-8000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| SWTPC 6800 | `swtpc-6800` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Tandy Vis | `tandy-vis` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Tatung Einstein | `tatung-einstein` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Tektronix 4050 | `tektronix-4050` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Telstar Arcade | `telstar-arcade` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Terebikko / See 'n Say Video Phone | `terebikko-slash-see-n-say-video-phone` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Texas Instruments TI-82 | `ti-82` | TilEm / MAME | Calculadora gráfica; emulación parcial por TilEm/MAME. |
| Texas Instruments TI-83 | `ti-83` | TilEm / MAME | Calculadora gráfica; emulación parcial por TilEm/MAME. |
| Texas Instruments TI-99 | `ti-99` | MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Thomson MO5 | `thomson-mo5` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Thomson TO | `thomson-to` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| TI Programmable Calculator | `ti-programmable-calculator` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Tiki 100 | `tiki-100` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Timex Sinclair 2068 | `timex-sinclair-2068` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Tomy Tutor | `tomy-tutor` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Tomy Tutor / Pyuta / Grandstand Tutor | `tomy-tutor-slash-pyuta-slash-grandstand-tutor` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| TRS-80 | `trs-80` | sdltrs / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| TRS-80 Color Computer | `trs-80-color-computer` | XRoar / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| TRS-80 MC-10 | `trs-80-mc-10` | XRoar / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| TRS-80 Model 100 | `trs-80-model-100` | MAME / VirtualT | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Uzebox | `uzebox` | Uzem / emulador Uzebox | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| V.Flash | `vflash` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| V.Smile | `vsmile` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| VC 4000 | `vc-4000` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Vector-06C | `06c` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Vectrex | `vectrex` | ParaJVE / MAME | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| VideoBrain | `videobrain` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Videopac+ G7400 | `videopac-g7400` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| WoW Action Max | `action-max` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| XaviXPORT | `xavixport` | MAME (parcial) | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Xbox | `xbox` | xemu / Cxbx-Reloaded | xemu/Cxbx-Reloaded; compatibilidad buena pero no total. |
| Xerox Alto | `xerox-alto` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| Zodiac | `zodiac` | MAME parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |
| ZX Spectrum Next | `zx-spectrum-next` | MAME / emulador parcial | Existe emulación, pero con compatibilidad variable, controles especiales o menos cobertura que las plataformas principales. |

## Placas y sistemas arcade

Se emulan principalmente mediante MAME/FinalBurn Neo.

| Plataforma | Slug | Emulador(es) / soporte | Notas |
|---|---|---|---|
| Arcade | `arcade` | MAME / FinalBurn Neo | MAME y FinalBurn Neo cubren la mayoría de sistemas arcade; la compatibilidad depende del driver. |
| Namco System 22 | `system-32` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Pinball | `pinball` | Visual Pinball / PinMAME / MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega Hikaru | `hikaru` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega Model 1 | `model1` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega Model 2 | `model2` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega Model 3 | `model3` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega ST-V | `stv` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega System 16 | `system16` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Sega System 32 | `system32` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Taito Type X | `type-x` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| Taito X-55 | `taito-x-55` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |
| ZiNc | `zinc` | MAME | Sistema arcade; depende de la cobertura del driver de MAME/FBNeo. |

## Plataformas de preservación o emulación experimental

Soporte MAME parcial, experimental o poco práctico.

| Plataforma | Slug | Emulador(es) / soporte | Notas |
|---|---|---|---|
| Aamber Pegasus | `pegasus` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Altair 680 | `altair-680` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Altair 8800 | `altair-8800` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Apple I | `apple` | MAME (parcial o experimental) | Apple I; emulación parcial con Apple1/MAME. |
| Apple III | `appleiii` | MAME / SARA | MAME/SARA; soporte parcial. |
| Apple Lisa | `apple-lisa` | MAME / LisaEm | MAME/LisaEm; soporte parcial. |
| Apple Pippin | `apple-pippin` | MAME | MAME; soporte parcial. |
| Astral 2000 | `astral-2000` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| AY-3-8500 | `ay-3-8500` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial de las consolas que lo usan. |
| AY-3-8603 | `ay-3-8603` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| AY-3-8605 | `ay-3-8605` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| AY-3-8606 | `ay-3-8606` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| AY-3-8607 | `ay-3-8607` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| AY-3-8610 | `ay-3-8610` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| AY-3-8710 | `ay-3-8710` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| AY-3-8760 | `ay-3-8760` | MAME (parcial o experimental) | Chip Pong de General Instrument; emulación MAME parcial. |
| Benesse Pocket Challenge V2 | `pocket-challenge-v2` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Benesse Pocket Challenge W | `pocket-challenge-w` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| BGR Computers Excalibur 64 | `excalibur-64` | MAME (parcial o experimental) | Ordenador poco conocido; sin emulador práctico. |
| Bit Corporation BIT 90 | `bit-90` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Black Point | `black-point` | MAME (parcial o experimental) | Plataforma de preservación sin emulador práctico conocido. |
| Cambridge Computer Z88 | `z88` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Casio FP-1000 & FP-1100 | `casio-fp-1000` | MAME (parcial o experimental) | Ordenador de bolsillo; emulación parcial/MAME. |
| Casio PB-1000 | `casio-pb-1000` | MAME (parcial o experimental) | Calculadora/ordenador de bolsillo;emulación parcial. |
| Casio Programmable Calculator | `casio-programmable-calculator` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| CDC Cyber 70 | `cdccyber70` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Champion 2711 | `champion-2711` | MAME (parcial o experimental) | MAME parcial; consola muy rara. |
| ClickStart | `clickstart` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Compal 80 | `compal-80` | MAME (parcial o experimental) | Ordenador S-100 poco documentado; emulación parcial/MAME. |
| Compucorp Programmable Calculator | `compucorp-programmable-calculator` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| COSMAC | `fred-cosmac` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| DEC GT40 | `gt40` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Didj | `didj` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Donner Model 30 | `donner30` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| ECD Micromind | `ecd-micromind` | MAME (parcial o experimental) | Equipo poco documentado; sin emulador práctico. |
| EDSAC | `edsac` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Elektor TV Games Computer | `elektor` | MAME (parcial o experimental) | Consola Pong educativa; MAME parcial. |
| Elektronika BK | `bk` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Evercade | `evercade` | MAME parcial / sin emulador dedicado | No hay emulador dedicado; algunos sistemas emulados por MAME. |
| Ferranti Nimrod Computer | `nimrod` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Game Master | `hartung` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Game Wave | `game-wave` | MAME (parcial o experimental) | Consola DVD interactiva; MAME parcial, emulación limitada. |
| GIMINI | `gimini` | MAME (parcial o experimental) | Familia de chips/consolas Pong; MAME parcial. |
| Hitachi S1 | `hitachi-s1` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| HP 3000 | `hp3000` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| HP 9800 | `hp-9800` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Hyper Neo Geo 64 | `hyper-neo-geo-64` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| HyperScan | `hyperscan` | MAME (parcial o experimental) | Consola de cartuchos con escáner; MAME parcial. |
| Ideal-Computer | `ideal-computer` | MAME (parcial o experimental) | Equipo poco documentado; sin emulador práctico. |
| Intel 8008 | `intel-8008` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Intel 8080 | `intel-8080` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Intel 8086 / 8088 | `intel-8086` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Jolt | `jolt` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Laser 200 | `laser200` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| LeapFrog Explorer | `leapfrog-explorer` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Leapster | `leapster` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Leapster Explorer/LeadPad Explorer | `leapster-explorer-slash-leadpad-explorer` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Magnavox Odyssey | `odyssey` | MAME | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Mattel Aquarius | `aquarius` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Meritum | `meritum` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Microtan 65 | `microtan-65` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| MOS Technology 6502 | `mos-technology-6502` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Motorola 6800 | `motorola-6800` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Motorola 68k | `motorola-68k` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| N-Gage | `ngage` | MAME parcial | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Nintendo 64DD | `64dd` | MAME (parcial) | MAME soporta parcialmente el periférico; emulación limitada. |
| North Star | `northstar` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Noval 760 | `noval-760` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Nuon | `nuon` | MAME (parcial o experimental) | Consola-reproductor DVD; MAME con soporte parcial. |
| Odyssey 2 | `odyssey-2` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Ohio Scientific | `ohio-scientific` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Oric | `oric` | MAME / oric emulators | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Oric Atmos | `atmos` | MAME / Oric emulators | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Ouya | `ouya` | MAME (parcial o experimental) | Consola Android; no tiene emulador específico (apps Android aparte). |
| PC-6001 | `pc-6001` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PC-8000 | `pc-8000` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PDP-1 | `pdp1` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PDP-10 | `pdp10` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PDP-11 | `pdp11` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PDP-7 | `pdp-7` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PDP-8 | `pdp-8` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Pebble | `pebble` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| PLATO | `plato` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| SC/MP | `scmp` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| SD-200/270/290 | `sd-200270290` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| SDS Sigma 7 | `sdssigma7` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sega Advanced Pico Beena | `beena` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sega CD 32X | `segacd32` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sega Dreamcast VMU | `vmu` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sharp MZ-2200 | `sharp-mz-2200` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sharp MZ-80B/2000/2500 | `sharp-mz-80b20002500` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sharp MZ-80K/700/800/1500 | `sharp-mz-80k7008001500` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sharp X1 | `x1` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Sharp Zaurus | `sharp-zaurus` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Signetics 2650 | `signetics-2650` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| SRI-500/1000 | `sri-5001000` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Super NES CD-ROM System | `super-nes-cd-rom-system` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Tapwave Zodiac | `zod` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Tele-Spiel ES-2201 | `tele-spiel` | MAME (parcial o experimental) | Serie de consolas Pong Philips; MAME parcial. |
| TIM | `tim` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Triton | `triton` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Versatile | `versatile` | MAME (parcial o experimental) | Plataforma muy oscura; sin emulador PC práctico conocido. |
| VIS | `vis` | MAME (parcial o experimental) | Plataforma muy oscura; sin emulador PC práctico conocido. |
| Visual Memory Unit / Visual Memory System | `visual-memory-unit-slash-visual-memory-system` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Wang 2200 | `wang2200` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Watara/QuickShot Supervision | `supervision` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Zilog Z80 | `z80` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| Zilog Z8000 | `zilog-z8000` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |
| ZX80 | `zx80` | MAME (parcial o experimental) | Soporte MAME parcial, experimental o sin uso práctico; puede requerir hardware original. |



## Cómo interpretar el catálogo de Preservarr

- Preservarr no ejecuta juegos: organiza, verifica e importa ROMs y metadata. La emulación se hace en el PC con RetroArch o emuladores independientes usando los archivos de la biblioteca.
- Para plataformas con muchos juegos, conviene usar el emulador específico de la familia y dejar MAME para arcade o para equipos antiguos sin alternativa.
- Las plataformas marcadas como **Solo preservación o experimental** suelen tener soporte en MAME pero no una experiencia de uso cómoda; son útiles para conservar ROMs, no para jugar habitualmente.
- Las plataformas no emulables, los servicios cloud, sistemas operativos, periféricos y plataformas sin emulador práctico se han retirado del catálogo de Preservarr.
- Las extensiones y DAM de cada plataforma en Preservarr ayudan a identificar el formato esperado; consulta también `apps/platforms/data/romm_platforms.json` para la ficha completa de cada una.
