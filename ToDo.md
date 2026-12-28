# Revisión de plataformas / DATs

Estado de la revisión completa de plataformas (solo lectura sobre DATs descargados en `/tmp/dats-all` y `/tmp/dats-review`).

## Hecho

- [x] MS-DOS migrado a PureDOS (`PureDOSDAT.xml` + extras), commit `6e1eaa4`.
- [x] PS3: añadida fuente extra No-Intro `Sony - PlayStation 3 (PSN).dat`.
- [x] PSP: añadida extensión `.pbp`.
- [x] PSVita: añadida extensión `.pkg`.
- [x] Revisadas las 339 plataformas del catálogo, 125 slugs con DAT primario (116 en catálogo + 9 huérfanos), 136 URLs de DAT y 16 fuentes extra.
- [x] Comprobado que solo PureDOS tiene bloques `<game>` con varios `<rom>`/`<disk>`; el resto de duplicados son alternativas, revisiones o formatos distintos.

## Punto 1: extensiones incompletas respecto al DAT

### Impacto alto / claro

- [x] `fds`: añadir `.qd` (289/680 entradas).
- [x] `c64`: añadir `.nib`, `.g64`, `.bin` (1.547 `.nib`, 25 `.bin`, 1 `.g64`).
- [x] `supergrafx`: añadir `.sgx` (5/5 entradas).
- [x] `pocket-challenge-v2`: añadir `.pc2` (75/75).
- [x] `game-dot-com`: añadir `.tgc` (23/23).
- [x] `sufami-turbo`: añadir `.st` (13/13).
- [x] `sega-pico`: dejar extensiones exactamente en `.md,.bin,.gen,.pco` (quitar `.iso`: solo cartuchos).
- [x] `wii`: añadir `.wad` para la fuente extra Digital (2.936 entradas).
- [x] `lynx`: añadir `.lyx` y `.bll` (321 `.lyx`, 78 `.bll` de 617).
- [x] `jaguar`: añadir `.abs` y `.cof`.
- [x] `zxs`: añadir formatos comunes del DAT TOSEC (`.scl`, `.trd`, `.mgt`, `.d80`, `.d40`, `.opd`, `.szx`, `.rom`, `.img`, `.csw`, `.fdi`, `.slt`, `.sp`, `.spg`, `.mdr`, `.ipf`, `.dck`, `.udi`).
- [x] `appleii`: añadir extensiones del DAT (`.a2r`, `.2mg`, `.edd`, `.aif`, `.bin`, `.d13`, `.fdi`, `.shk`, `.wav`).
- [x] `acpc`: añadidos `.cpr`, `.bin`, `.rom`, `.wav`, `.raw`, `.tzx`, `.hxcstream` (`.mp3` es audio y se omite).
- [x] `thomson-mo5` y `thomson-to`: añadir `.m5`, `.m7`, `.k5`, `.sap`, `.qd`, `.sd`, `.wav`.
- [x] `pc-8800-series`: añadir `.hfe`, `.scp`, `.t88`, `.cas`, `.wav`.
- [x] `enterprise`: añadir `.dtf`, `.bas`.
- [x] `vic-20`: añadir `.a0`, `.20`, `.40`, `.60`, `.bin` (convención No-Intro).
- [x] `dc`: añadir `.bin` (todas las entradas Redump son pistas `.bin`; el resto de Redump ya acepta `.bin`).
- [x] `gamegear`: añadir `.sms` (25 entradas).

### Impacto menor / casos límite

- [x] `snes` y `sfam`: añadir `.bin` (12 entradas).
- [x] `n64`: añadir `.bin`, `.cmd` (6 y 1 entradas).
- [x] `nds`: añadir `.bcn`, `.bin`, `.ids` (55, 23 y 5 entradas).
- [x] `sg1000` y `sc3000`: añadir `.sf` (3 entradas).
- [x] `atari800`, `atari-xegs`, `atari8bit`: añadir `.atx`, `.raw` (y `.bin` en `atari8bit`).
- [x] `palm-os`: añadir `.bin`, `.cfl`, `.dat`, `.bmp`, `.scc`, `.tga`, `.trt`.
- [x] `x1`: añadir `.wav`.
- [x] `epoch-super-cassette-vision`: añadir `.1` (convención del DAT).
- [x] `epoch-cassette-vision`: `.bin777` es una anomalía del DAT TOSEC; revisado y no se añade.

### No cambiar

- `nes` / `famicom`: las 6.648 entradas `.unh` son headerless y están excluidas a propósito.
- `ps3`, `psvita`, `psp`: ya corregidos; `.edat`, `.ptf`, `.sfo`, etc. son DLC/temas/ficheros internos.

## Punto 2: fuentes DAT que necesitan revisión o sustitución

- [x] `psp-minis`: sustituido el stub de Libretro (1 entrada) por el DAT oficial No-Intro `Minis (Decrypted)` (553 `.iso`). Añadido extra `Encrypted (PKG)` (553 `.pkg` + `.rap` de licencia) y extensión `.pkg`; los `.rap` no se aceptan como ficheros de juego.
- [x] `nintendo-dsi`: sustituido el primario mal etiquetado (era `Digital`) por el DAT oficial No-Intro de cartucho `DSi (Decrypted)` (70 juegos / 80 entradas `.dsi` y `.bin`). Mantenidos `Digital` (1068 juegos DSiWare) y `Encrypted` (69 juegos) como extras. Datos servidos desde el mirror público de Retro Distro con URLs inmutables por SHA-256.
- [x] `wiiu`: sustituido el primario GameTDB (`.wua` sin hashes y `.wux` duplicando hashes de Redump) por el DAT oficial Redump Wii U (543 `.iso` jugables con hashes). Descartado el extra Digital/NUS: son 3.366 ficheros de contenido (`.h3`, numéricos, sin extensión), no juegos jugables. Sin fuentes extra.
- [x] `xbox360`: primario sustituido por snapshot oficial Redump actual (3751 juegos / 3761 entradas, 3741 `.iso` jugables y 10 discos `.cue`/`.bin` de instalación/actualización que no se añaden como extensiones). Descartados los extras Games on Demand (vacío), Title Updates (no jugable) y Digital (34.434 ficheros de contenido hexadecimales/sin extensión, no `.iso`/`.god`); migración elimina los extras obsoletos.
- [ ] `3ds` / `new-nintendo-3ds`: la extra New Nintendo 3DS Digital está asignada a `3ds`, con 107/119 entradas `tmd` sin extensión; `new-nintendo-3ds` no tiene extra digital y su primario solo tiene 10 `.3ds`.
- [x] `switch`: corregida la ruta al GameTDB actual (`metadat/gametdb/Nintendo - Nintendo Switch.dat`, 5065 `.xci`, 785 sin CRC por falta de volcado). No hay DAT público fiable de `.nsp`: los catálogos No-Intro de Switch son login-only y parciales. Se mantiene `.nsp` como extensión jugable aunque no sea verificable con DAT; sin extras.
- [ ] 9 fuentes primarias huérfanas sin entrada en el catálogo: `j2me`, `symbian`, `zeebo`, `e-reader-slash-card-e-reader`, `scummvm`, `wasm-4`, `z-machine`, `handheld-electronic-lcd`, `pico`. Decidir entre añadir plataformas al catálogo o eliminar las fuentes.
- [ ] 223 plataformas del catálogo sin fuente DAT (`arcade` usa MAME; el resto son sistemas menores sin DAT público o pendientes de importación manual).

## Punto 3: detector / partidas multi-fichero

- [x] Confirmado que no hay más DATs con bloques multi-ROM como PureDOS. Los oficiales nuevos de `psp-minis` (`.pkg`+`.rap`) y `nintendo-dsi` (`.bin`+footer/BIOS) tienen bloques multi-ROM, pero son alternativas/metadatos de licencia o BIOS, no sets multi-fichero de juego.
- [x] `PICO-8` `Fare Well` tiene dos `<rom>` en un bloque, pero es un artefacto del DAT, no un set multi-fichero.
- [ ] Casos especiales reales sin marcador de parte: paquetes partidos de PS3 PSN (`_bg_1`/`_bg_2`) y algunos DLC de PSVita con varios `.pkg` bajo el mismo nombre. Solo detectarlos si se define una regla explícita.
- [x] No cambiar la completitud genérica basada en marcadores de título.
