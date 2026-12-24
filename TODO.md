# Pending Tasks (added 2026-12-24)

## 📦 Copia física ZIP-aware entre juegos owned (media prioridad)
- Cuando un juego owned le falta fichero crítico y otro owned de misma familia clone lo posee, copiar físico.
- **Requisito ZIP:** descomprimir origen, añadir/actualizar miembros dentro del destino (manteniendo los existentes), re-empaquetar.
- **Activación:** Setting `auto_complete_missing_zip_files = True` en plataforma o botón "Completar set" en ficha detalle.
- **Nota:** Sin comandos CLI; UI o background jobs automáticos.

## 🔍 Detección automática sets incompletos (alta prioridad)
- Después sync/import, señalar automáticamente juegos owned con `arcade_set_incomplete = True` o `missing_part_markers` no vacío.
- UI: badge con número en listado de plataforma o menú lateral.
- Al entrar: listar ficheros faltantes y ofrecer "Completar desde otros juegos owned".
- **Flujo automático:** usuario no ejecuta comandos.

## 🎨 Mejoras UI menores (baja prioridad)
- Listado plataformas: badge set-layout y versión MAME.
- Ficha plataforma: selector `set_layout` y `set_layout_version`.
- Ficha juego: sección "Integridad set" expandible con states de members.

## 💡 Filosofía: "Cero comandos"
- **Todas operaciones son UI-driven o background jobs automáticos.**
- **Sync DAT, import folder, completar sets, detectar incompletos:** acciones de interfaz o programadas.
- **Comandos `manage.py`:** solo admin/desarrollador (migraciones, reparaciones, reconstrucción índices).
- **Setting `auto_*` por plataforma:** `auto_complete_missing_zip_files`, `auto_detect_incomplete_sets`, `show_romset_badge` controlan comportamiento sin tocar código.

## 📋 Orden ejecución propuesto
1. **Detección automática sets incompletos** tras sync/import (usa `arcade_set_incomplete` existente).
2. **Copia física ZIP-aware** (lógica compleja, aislada, opcional).
# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

> Context: personal/self-hosted use. Prioritize pragmatic improvements; avoid
> enterprise-only requirements (e.g. mandatory 2FA/SSO).

## Gestión de ROMs Arcade / MAME (2026-12-19)

Objetivo: dejar de usar el `MAME.dat` consolidado de Libretro como si fuera
una definición completa de sets y gestionar cada máquina MAME como un set
completo de ROMs, con versión de MAME seleccionable y sin romper el resto de
plataformas.

### Decisiones acordadas

- **Modelo de datos**: una máquina MAME es la unidad de catálogo; sus ROMs
  y discos son ficheros requeridos dentro del set. Guardar `short_name`,
  `description`, `year`, `manufacturer`, `cloneof`, `romof`, `sampleof`,
  `isbios`, `isdevice`, `runnable`, `device_refs`, `sourcefile` y, por fichero,
  `merge`, `optional`, `status`, `is_disk`, `rom_region`, CRC/MD5/SHA1/tamaño.
- **Fuente de datos**: usar ListXML/DAT oficial de MAME versionado (fuente
  principal progetto-SNAPS `https://www.progettosnaps.net/dats/MAME/`, con
  versiones históricas; alternativa oficial
  `https://mamedev.org/release.html`, mirror
  `https://github.com/AntoPISA/MAME_Dats` y XML local generado con
  `mame -listxml`). No descargar ni ejecutar el binario de MAME en el servidor
  como método normal; permitir subida de XML/DAT o URL propia como alternativa.
- **Versión por plataforma**: selector de versión MAME fijada (no
  autoactualizar en silencio), aviso de nueva versión, caché por versión,
  cambio con preview de impacto y sin borrado automático. Mostrar versión,
  fuente, fecha y checksum.
- **Diseño de set**: soportar `non-merged` (recomendado por defecto: cada
  ZIP es autónomo con ROMs de padre/BIOS/dispositivo), `split` (estándar
  MAME; padre/BIOS como dependencias separadas) y `merged` (ROMs de padre y
  clones combinadas en el ZIP del padre, con BIOS/dispositivos como
  dependencias externas).
- **Identidad arcade**: un `Game` por máquina con `short_name` como
  identidad y `description` como título visible; el ZIP esperado se llama
  `<short_name>.zip`. En Arcade no aplicar 1G1R, agrupación de variantes
  regionales ni agrupación de revisiones; `cloneof` es relación de dependencia
  y visualización, no motivo para fusionar o borrar juegos. BIOS y
  dispositivos no se listan como juegos normales: se muestran como
  dependencias. `nodump`/`baddump` se muestran como estado conocido, no como
  fallo eterno de descarga.
- **CHD, samples y software lists**: los discos CHD MAME se verifican/
  importan en `<short_name>/<disk>.chd` (Fase 8) y los samples MAME en
  `samples/<sampleof>.zip` (Fase 10). La verificación profunda CHD es opcional
  (Fase 11). Software lists quedan como recurso separado para una fase
  posterior.
- **Migración segura**: no reemplazar el catálogo Arcade actual de forma
  destructiva. Detectar la fuente Libretro antigua, previsualizar asociación
  por nombre de ZIP/CRC, conservar `Game` cuando sea inequívoco y dejar los no
  asociados como «sin identificar» sin borrar ficheros.

### Fuera de alcance (fases posteriores)

Los CHD MAME (`disk`) se verifican por SHA1/MD5 de cabecera con `chdman info`
y se almacenan como `<short_name>/<disk>.chd` (Fase 8), con verificación
profunda opcional (`chdman verify`, Fase 11). Los samples MAME (`sampleof` +
`<sample>`) se verifican/importan en `samples/<sampleof>.zip` (Fase 10). El
layout `merged` está soportado en la Fase 9.

Sigue fuera de alcance:

- **Software lists**: los catálogos MESS/software list no se importan ni se
  gestionan como sets Arcade aquí.

### Fases de implementación

- [x] **Fase 1 — Parser y persistencia MAME ListXML**: parser XML/texto de
  máquinas y ficheros MAME (`rom`, `disk`, `merge`, `optional`, `status`,
  `rom_region`, BIOS/dispositivo/runnable, `device_ref`, descripción, año,
  fabricante, `sampleof`, `sourcefile`), modelos `DatMachine`/campos nuevos de
  `DatGame`, migración y sync/import guardando metadatos. Tests de parser y
  persistencia. Sin cambiar aún el catálogo ni el escaneo.
- [x] **Fase 2 — Cálculo de sets**: helper compartido `apps/dats/mame_sets.py`
  (`MameSetResolver`, `MameSetDefinition`, `MameSetMember`) para resolver
  `non-merged`/`split`: ROMs requeridos, opcionales, `nodump`/`baddump`,
  BIOS/dispositivos vía `device_ref`, `cloneof`/`romof`, `merge`, conflictos de
  nombres y expectativas exactas de miembros del ZIP `<short_name>.zip`.
  `non-merged` incrusta también las ROMs de dispositivos y usa el nombre XML
  de cada ROM (incluidas las compartidas con alias); `split` omite las entradas
  con `merge` y expone las dependencias externas. Los `disk`/CHD se separan del
  ZIP y quedan pendientes para la fase de CHDs. Tests con ListXML reales de
  varias versiones, casos BIOS/dispositivos, opcionales, `nodump`, duplicados,
  conflictos y modelos persistidos. Sin cambiar aún catálogo ni escaneo.
- [x] **Fase 3 — Fuente versionada y selector**: `apps/dats/mame_source.py`
  parsea la página de progetto-SNAPS (versiones, fechas y paquetes `.7z` por
  versión), descarga con límite de tamaño, extrae únicamente
  `DATs/MAME <version>.dat` con `py7zr`, guarda checksum SHA-256 y mantiene
  una caché por versión sin borrar versiones anteriores. Campos nuevos de
  `Platform` (`mame_version`, `set_layout`, `mame_dat_source`, `mame_dat_url`)
  con migración `platforms.0019`; `non-merged` por defecto, `split` opcional.
  `sync_platform_dat` usa la versión fijada para Arcade, admite fuente
  progetto-SNAPS, URL propia con descarga condicional y subida manual
  (el parser reconoce también DAT MAME Logiqx `<datafile>` con `<machine>`).
  Comando `import_mame_xml` / extensiones de `import_dat` para XML local
  generado con `mame -listxml` sin ejecutar MAME. UI de plataforma con
  selector de versión/layout, aviso de versión nueva, preview de impacto y
  confirmación explícita sin modificar ni borrar archivos de biblioteca,
  más subida manual e importación por URL. Tests de parseo de versiones,
  descarga/extracción/caché, sync versionado, preview/aplicación, URL,
  comando local y vistas.
- [x] **Fase 4 — Catálogo Arcade**: identidad por `short_name`, títulos
  `description`, sin 1G1R/version grouping en Arcade, BIOS/dispositivos como
  dependencias, migración con preview desde Libretro y exclusión segura de
  duplicados de clones. `Game.short_name` (migración `games.0012`, único por
  plataforma cuando no está vacío) identifica cada máquina MAME y el ZIP
  esperado es `<short_name>.zip`; el sync Arcade crea/actualiza un `Game` por
  máquina `runnable` no BIOS/dispositivo usando `description` como título, sin
  aplicar 1G1R ni agrupación de versiones/clones. El detalle de juego expone
  dependencias BIOS/dispositivo/parent y estados `nodump`/`baddump`/opcional.
  La migración detecta el DAT Libretro legacy, previsualiza asociaciones
  inequívocas por nombre de ZIP/CRC/título/descripción conservando `Game`,
  metadatos, estado y ficheros, y deja duplicados/ambiguos/no asociados como
  ficheros sin identificar sin borrar nada. Los duplicados Arcade sólo detectan
  copias exactas del mismo set/fichero, nunca clones. Tests de catálogo,
  matching por `short_name`, migración preview/aplicación, dependencias y
  duplicados Arcade.
- [x] **Fase 5 — Verificación completa del ZIP**: identificar por nombre de
  ZIP/short name, inspeccionar todos los miembros, comparar nombres, tamaños y
  CRC/SHA1, guardar miembros/estado (`GameFileMember` o equivalente), detectar
  faltantes, extras, hashes incorrectos y versión incompatible; actualizar
  integridad y detalle de juego. Implementado con `GameFileMember` (migración
  `library.0009`), verificación MAME multi-miembro contra `MameSetResolver`
  (incluido `non-merged`/`split`, `nodump`/`baddump`/opcionales y conflictos),
  estado de integridad/completitud en el detalle de juego, issues de
  integridad para miembros faltantes y metadatos de set/versión, y tests de
  set completo, faltantes, extras, CRC/SHA1/tamaño, máquina/versión
  desconocida, `split`, integridad y UI.
- [x] **Fase 6 — Importación, descargas y renombrado**: importar sets completos
  o acumular ROMs sueltas hasta completar el ZIP; búsqueda de ROMs concretas
  faltantes; no aceptar fragmentos como juego completo; renombrar ZIP a
  `<short_name>.zip` sin tocar miembros; duplicados sólo de copias exactas del
  mismo set. Implementado con `apps/library/arcade.py` e integración en
  importación directa, importación de carpetas y descargas: los ZIP completos
  se instalan sin recomprimir como `<short_name>.zip`; las ROMs sueltas
  (incluidas BIOS/dispositivos de sets `non-merged`) se acumulan miembro a
  miembro en el ZIP canónico hasta completar el set y un fragmento nunca se
  considera set completo. La búsqueda automática/interactiva se habilita para
  sets Arcade incompletos, consulta y selecciona miembros concretos faltantes
  (`pacman.6e`, etc.) o el set completo, y rechaza descargas dirigidas a
  miembros ya presentes. Renombrar un ZIP Arcade usa `<short_name>.zip` sin
  tocar el contenedor ni sus miembros, y los duplicados comparan el contenido
  exacto del set (miembros del ZIP o bytes), nunca un CRC parcial. Tests de
  importación completa, acumulación de ROMs sueltas y ZIP parciales,
  importación de carpetas, búsqueda/selección de miembros faltantes, renombrado,
  duplicados exactos y no regresión.
- [x] **Fase 7 — Cierre**: UI de completitud/dependencias, traducciones,
  README/CHANGELOG, tests de regresión (clones, cambio de versión sin borrado,
  sets incompletos/extras, migración) y validación completa (`ruff`,
  `manage.py check`, `makemigrations --check`, suite). Implementado con
  resumen de completitud en el detalle de juego (badge general, versión MAME,
  layout, recuento de miembros obligatorios/opcionales/`nodump`/discos,
  listas visibles de faltantes/discrepancias/extras/desconocidos y estados por
  fichero), metadatos MAME y de miembros en la página de integridad, catálogo
  completo de traducciones al español actualizado y compilado, sección
  **Arcade / MAME** en el README con alcance y fuera de alcance explícitos, y
  tests de regresión de UI/traducciones, metadatos de integridad, cambio de
  versión sin borrar archivos, clones, sets incompletos/extras y migración.

- [x] **Fase 8 — CHD/discos MAME**: verificar e importar los discos MAME como
  parte del set. Verificación de CHD por SHA1/MD5 de cabecera con `chdman info`
  sin extraer la imagen (`Data SHA1` o `SHA1`), miembro `GameFileMember` para
  cada disco, detección de faltantes/hash incorrecto, completitud de juego
  teniendo en cuenta el ZIP y los CHD, issues de integridad para discos
  faltantes, importación directa y por carpeta a `<short_name>/<disk>.chd`,
  búsqueda de discos concretos faltantes, renombrado a layout canónico y tests
  con `chdman`. Samples y software lists siguen fuera de alcance.
- [x] **Fase 9 — Layout `merged`**: soporte del layout `merged` de MAME.
  `MameSetResolver` combina las ROMs únicas del padre y todos sus clones en el
  archivo del padre (`archive_machine`/`family`), omite entradas `merge`
  duplicadas y mantiene BIOS/dispositivos/`romof` como dependencias externas;
  verificación/escaneo validan el ZIP del padre contra la familia completa y
  marcan como propietarios a padre y clones; importación directa, importación
  por carpetas, búsqueda, renombrado y CHD usan el nombre corto del padre;
  selector de layout, migración `platforms.0020`, vista previa y tests de
  resolución, verificación, importación, agrupación en carpetas y renombrado.
- [x] **Fase 10 — Samples MAME**: parser/persistencia de `<sample>` por
  máquina, resolución de `sampleof` y nombres requeridos, verificación de
  `samples/<sampleof>.zip` con miembros de estado `sample`, detección de
  faltantes/extras, importación directa y por carpeta, renombrado canónico,
  completitud/detalle de juego, issues de integridad y tests.
- [x] **Fase 11 — Verificación profunda CHD opcional**: campo
  `Platform.mame_chd_deep_verify` desactivado por defecto; cuando se activa,
  `DatVerifier` ejecuta `chdman verify` además de la comprobación rápida de
  cabecera SHA1/MD5. Incluye migración, UI/edición, información en detalle de
  plataforma y tests de activado/desactivado/fallo.
- [x] **Rendimiento de detalle MAME**: resolución dirigida por máquina
  (`MameSetResolver.from_dat_file_machine`) para no cargar las 376k entradas
  del DAT completo en cada vista de juego; el detalle de juego baja de cargar
  todo el DAT varias veces a consultas indexadas por máquina/dependencias.
  Software lists siguen fuera de alcance.

- [x] **Fase 12 — MAME update en segundo plano**: vista previa y aplicación
  de cambios de versión/layout MAME se ejecutan como `BackgroundJob`
  (`mame_update`) en lugar de bloquear la petición HTTP; pantalla de progreso
  con refresco automático, notificación al terminar, migración de choices y
  tests de flujo completo. Evita timeouts 504 al descargar/parsear/importar el
  DAT MAME.

### Próximo paso

- Ninguno: fases 1–12 completadas. Sigue fuera de alcance únicamente
  **software lists** y queda como mejora futura el catálogo remoto del roadmap
  general.

## Unificación de identidad y acceso a DAT (2026-12-17)

- [x] **Índice/resolver común de DAT**: `apps/dats/index.py` (`DatIndex`,
  `DatEntry`, `lookup_crc_entry`, `match_payload_maps`) carga los DAT de una
  plataforma, aplica clone list + `cloneof` y expone búsquedas por CRC, nombre
  exacto, título DAT, título laxo, título de release, grupo de variantes y
  parte (`Disc`/`Side`/`Tape`/`Part`).
- [x] **Consumidores usando el índice común**: duplicados, renombrado,
  playlists, importación, verificación, indexadores, RomM sync y exportaciones
  ya no mantienen índices/reglas de matching propias.
- [x] **Precedencia de matching compartida**: `GameIndex` y
  `TargetedGameMatcher` usan la misma función de resolución; RomM usa
  `GameIndex.match_titles()`.
- [x] **Tests de contrato**: índice compartido, paridad `GameIndex` vs
  `TargetedGameMatcher`, marcadores únicos esperados en playlists y suite
  completa.
- [x] **Punto 2 — multi-parte en descargas y playlists**: `apps/library/parts.py`
  detecta partes esperadas/propias/faltantes usando el índice y los marcadores
  comunes. Descargas, búsqueda automática, acciones de UI y listados permiten
  `Disc 2`/`Side B` en juegos ya parcialmente presentes y buscan juegos `OWNED`
  incompletos; los duplicados eliminan copias repetidas de una misma parte sin
  tocar las demás.
- [x] **Punto 3 — caché de `DatIndex`**: índice cacheado por plataforma con
  firma de DAT/clone list e invalidación por señales de `DatFile`/`DatGame` y
  por sync/importación, evitando reconstruirlo en búsquedas y verificaciones
  repetidas.
- [x] **Punto 4 — tests de contrato cruzados**: títulos con acentos y signos,
  `(Namco)`/`(Tengen)`, `(Retro-Bit Generations)`, clones localizados P/C,
  `Disc`/`Side`/`Tape`/`Part`, paridad entre índice DAT, catálogo, matcher SQL,
  importación de carpetas, duplicados y descargas.

## Technical status

- Test suite: 874 tests passing (`python manage.py test`).
- `python manage.py check` passes; no pending migrations (`makemigrations --check`).
- `ruff check apps preservarr manage.py` passes.
- No unresolved `TODO` or `FIXME` markers in the application code.

## Review findings (2026-12-14)

- [x] **Renaming uses the original DAT ROM name**: the preview and apply flows
  now resolve the matching `DatGame` entry (by CRC, clone group, title, region
  and archive member) and use its `rom_name` instead of the catalogue game
  title. Covered by tests for CRC and non-CRC matches.
- [x] **`PRESERVARR_WORKERS` default**: now `5` in `settings.py`, matching
  `.env.example`, Compose and the README.
- [x] **Lint configuration/CI**: added `pyproject.toml` with a pragmatic Ruff
  baseline (`E4`, `E7`, `E9`, `F`, `I`), fixed the existing findings, added
  `make lint` and a CI lint step.
- [x] **Stale temp dirs**: added `cleanup_temp` and `make clean-temp`, plus
  tests. Directories matching the import/DAT/backup/restore temp prefixes are
  removed only when older than the configured age (default 24 h).
- [x] **Test tooling**: README now states that Preservarr uses Django's test
  runner and documents `make test`, `make lint` and `cleanup_temp --dry-run`.
- [x] **Docker Compose dev compatibility**: README documents the v2.24+ minimum
  for `ports: !override`.
- [x] **Defensive broad exception handlers**: reviewed. The remaining broad
  catches sit at intentional boundaries (unmigrated database, health checks,
  background workers and external services) and either re-raise, log or record
  the failure; no change was required in this pass.

## Performance

- [x] **Audit N+1 queries in heavy views**: history, queue, files, unmatched
  files and the dashboard now have query-count regression tests. Also fixed an
  N+1 in download reconciliation (`game.files.exists()` per game) by loading
  the game ids that have files in one query.
- [x] **Add dev profiling for slow queries**: `PRESERVARR_SQL_LOG=true` logs
  every SQL statement through `django.db.backends` at DEBUG level; documented
  in the README and `.env.example`.
- [x] **Review pagination/memory use on large lists**: the dashboard recent
  games panel now paginates the queryset directly instead of slicing 100 rows
  into memory. History, queue, files, unmatched files and integrity already
  paginate querysets.
- [x] **Review indexes against real queries**: added a `(status, monitored)`
  index for dashboard/catalogue aggregates and changed the file index to
  `(game, ignored, relative_path)` while adding `relative_path` for the
  default file ordering.
- [x] **Reduce background-job contention**: added
  `PRESERVARR_HEAVY_WORKERS` (default `1`) to cap concurrent scans, imports,
  downloads, DAT updates, catalogue resets, RomM syncs, backups and integrity
  scans, leaving workers free for quick jobs.
- [x] **Cache expensive aggregates**: dashboard statistics are combined into a
  single game aggregate plus file/platform queries and cached for 60 seconds
  under the catalogue revision, so scans/imports invalidate them automatically.
- [x] **Document scaling path**: README now explains when to prefer PostgreSQL
  and how to tune the worker limits.

## Importer and database I/O fixes

- [x] **Stop rewriting `BackgroundJob.data` for every imported file**: folder
  import now stores file-level results in the normalized `ImportItem` model
  (`job` FK, path/file/game/platform/status/message, `processed` boolean) and
  flushes them in batches (100 items or 1 s). `job.data` only keeps counts and
  parameters; the `processed` rows double as the resume checkpoint and legacy
  `items`/`processed` JSON keys are dropped on resume. The UI queries, filters
  and paginates rows in SQL, and migration `0049_delete_legacy_import_jobs`
  removes old import jobs that stored items in JSON.
- [x] **Store a bounded, time-limited import history**: `ImportItem` now
  stores only real actions (`imported`, `skipped`, `failed`, `moved`,
  `renamed`) with source path, destination, game, platform and message.
  Ignored results (`unmatched`, `duplicate`, preview-only `ready`) only update
  aggregate counters. `PRESERVARR_IMPORT_HISTORY_DAYS` (default 90, `0`
  disables) controls retention, purged by the scheduled
  `import_history_cleanup` task and `cleanup_import_history` command, while
  the UI filters and paginates the stored records.
- [x] **Reuse DAT and catalogue indexes across an import batch instead of
  loading every entry per file**: `import_source()` now accepts an
  `ImportCache` shared by `import_folder()`, which builds `_dat_lookup`,
  `build_game_index` and `DatVerifier` once per platform per batch (the
  verifier reuses the `by_crc` map from the same DAT load). `_match_entry()`
  reuses the CRC already computed during verification instead of reading the
  payload again. Added a regression test asserting indexes are built once per
  platform even when several files are imported from the same batch.
- [x] **Avoid loading full platform DATs into memory for folder imports**:
  folder imports now pass the CRC-matched `DatGame` entry and catalogue `Game`
  into `import_source()`, verify payloads with targeted `(dat, crc)`/`crc`
  queries through a lazy `DatVerifier` with a bounded cache, and resolve games
  through targeted normalized-title columns (`match_variant_title`,
  `match_release_title`, `match_loose_title`) instead of `build_game_index`.
  Multi-member archives, headerless CRC variants, duplicate CRCs and naming
  semantics are preserved, while standalone download imports keep the full
  per-platform fallback lookup.
- [x] **Extract only the needed payload and avoid a full temp round-trip**:
  `import_folder()` now passes the matched `DatGame` entry and payload to
  `import_source()`, which selects only that ZIP/7z member, streams it directly
  to the destination compressor and reuses the resolved entry instead of
  running `_match_entry()` again. The temporary workspace is created lazily
  only for nested archives, CHD tooling or other fallbacks and removed in
  `finally`. Downloads and other standalone `import_source()` callers use the
  same streaming path while preserving archive/nested-directory behavior.
- [x] **Compress in blocks and streaming**: ZIP/7z members are exposed as
  bounded-memory stream payloads (`ZipMemberPayload` and py7zr-backed
  `SevenZipMemberPayload`) and compressed directly by ZIP deflate or 7z LZMA2
  in 1 MiB chunks, without writing temporary uncompressed files. CSO/ZSO
  sources decode blocks straight into the destination compressor/index writer,
  and raw CSO/ZSO/CHD or same-named single-member ZIP/7z sources already in
  the platform destination format are copied without recompression. CRC
  failures clean up the partial destination. Only CHD creation still stages a
  seekable input file because `chdman` requires one.
- [x] **Avoid rescanning the whole platform after every download import**:
  added `index_library_files()`, which verifies and indexes only the paths an
  import wrote, reusing the importer's cached verifier/catalogue index and
  leaving unrelated files untouched. `import_source(scan=True)` and folder
  import batches use it instead of walking the platform with `scan_root()`, so
  downloads and batches no longer rescan the entire library for each file. The
  download sync still rescans a platform once per batch when an import was
  skipped, to repair a previously interrupted import.
- [x] **Remove the external 7-Zip CLI helper and use `py7zr` only**: deleted
  `apps/library/sevenzip.py`, removed its use from importing, dropped the
  `7zip` Docker package and updated tests/docs. 7z archives now use py7zr
  streaming exclusively; unsupported filters (for example BCJ2) fail with a
  clear error telling the user to extract the archive manually before
  importing.
- [x] **Bound the SQLite WAL growth**: configured
  `PRAGMA wal_autocheckpoint` (`PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT`, default
  1000 pages) and `PRAGMA journal_size_limit`
  (`PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB`, default 64 MiB) on every SQLite
  connection, with tests. README and `.env.example` document the limits and
  safe `wal_checkpoint(TRUNCATE)`/`integrity_check` recovery with the app
  stopped. A weekly SQLite `ANALYZE` task (`sqlite_analyze`) is scheduled and
  defers itself every 15 minutes while background jobs are active; scheduled
  VACUUM is intentionally not automatic (it requires exclusive access) and
  manual guidance is documented.

## Security (pragmatic, personal use)

- [x] **Safe defaults for deployment**: `DEBUG` now defaults to `False` and
  startup raises `ImproperlyConfigured` outside DEBUG when `SECRET_KEY` is
  empty or a known placeholder (the test runner and explicit `DEBUG=true`
  development remain exempt). CI sets a test secret for `manage.py check`.
- [x] **API keys only in the header**: `?apikey=` support was removed;
  requests must send `X-Api-Key`. Added a regression test and updated the API
  schema, README and docs.
- [x] **Harden HTTP headers**: added `Permissions-Policy` and a
  `Content-Security-Policy-Report-Only` header (set
  `PRESERVARR_CSP_REPORT_ONLY=false` to enforce). The bundled Nginx config now
  sends the same security headers for `/static/` and `/media/` responses.
- [x] **Container hardening**: the image runs Nginx and Gunicorn as an
  unprivileged user (UID/GID 1000 by default, configurable with
  `PRESERVARR_UID`/`PRESERVARR_GID`), drops all capabilities and enables
  `no-new-privileges` in Compose, uses `umask 027`, keeps the top-level data
  directory at mode `750`, and uses unprivileged Nginx temp paths while
  preserving graceful shutdown.
- [x] **Review external-URL handling**: added shared URL validation for
  webhooks, indexers, RomM, metadata, covers, DAT downloads, download clients
  and direct downloads (http/https only, host/port checks, validated redirects,
  explicit timeouts and response/download size limits). Internal/LAN targets
  such as `http://gluetun:8888` are allowed by default;
  `PRESERVARR_STRICT_OUTBOUND_URLS=true` enables optional blocking of
  loopback, private, link-local and reserved addresses.
- [x] **Subprocess/path review**: all subprocess calls use argument lists
  without `shell=True` (PostgreSQL helpers are restricted to `pg_dump` and
  `pg_restore`, `chdman` is resolved with `shutil.which` and wrapped errors),
  backup archive path traversal is rejected, 7z members with unsafe paths or
  symlinks are rejected, and folder/import scans skip symlinks.
- [x] **Dependency/image maintenance**: Dependabot watches pip, GitHub Actions
  and Docker; `pip-audit` is in `requirements-dev.txt`, `make audit`, and a
  scheduled Security workflow. Optional image scan commands are documented in
  the README.
- [x] **Session hygiene**: added `PRESERVARR_SESSION_AGE_HOURS` (14 days by
  default), session deletion/rotation on password change/reset, 2FA changes,
  passkey changes and user deactivation.

## Possible improvements

- [x] **Health probes**: added public `/health/live` and `/health/ready`
  endpoints (with and without trailing slash). Readiness checks database,
  cache and data-directory access and returns `503` when unavailable; Compose
  now uses `/health/ready/` for its healthcheck.
- [x] **API key UX**: added a rotation action that replaces the secret while
  keeping name, scope and expiry, plus optional last-use metadata (time, IP
  and origin/referrer) shown in Settings and exposed read-only in the API.
- [x] **Stricter import/cover validation**: added upload size/format checks for
  backup archives, DAT and clone-list files; capped ZIP/7z members and expanded
  sizes; validated cover image bytes, MIME, size and pixel dimensions.
- [x] **Per-job performance metrics**: background jobs now record duration,
  processed files and processed bytes; the Metrics page lists recent jobs.