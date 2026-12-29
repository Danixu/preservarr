# Changelog

All notable changes to Preservarr are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [0.27.1] - 2026-12-29

### Fixed

- Multi-file DOS ZIP packages are now imported as one batch: all expected
  members are copied or repacked into a single destination archive, while
  unexpected extra members are ignored with a warning instead of being
  copied into the library. Exact packages use a fast whole-archive copy.

## [0.27.0] - 2026-12-29

### Added

- Download queue items now use explicit `Waiting to import` and `Importing`
  states. Completed qBittorrent downloads move to `Waiting to import` first
  and are imported in a separate sequential step, with recovery for items
  left in `Importing` after a process restart.
- The download queue now hides completed/skipped items by default, keeps
  failed items visible, and orders active work with `Importing` first,
  followed by `Waiting to import`, `Downloading` by progress, `Queued`, and
  `Failed`. Added badges and proper localized empty states.
- Added configurable retention for terminal download queue history:
  completed/skipped rows are purged daily after
  `PRESERVARR_DOWNLOAD_HISTORY_DAYS` (90 days by default, `0` disables it),
  while active, waiting, importing and failed rows are kept.

## [0.26.3] - 2026-12-29

### Added

- The single-game and bulk game deletion modals now include a checkbox to
  also delete linked ROM files from disk. It is unchecked by default, checks
  that every path stays inside its library root, reports missing or undeletable
  files, and still records the game exclusion so DAT updates do not recreate
  it.

### Fixed

- Synchronised the Spanish translation catalogue with the latest templates
  and messages, translating deleted-game pages, import progress, stalled
  import notifications, temporary cleanup and the new file-deletion options.

## [0.26.2] - 2026-12-29

### Added

- Added a daily **Temporary files cleanup** scheduled task. It removes
  orphaned `preservarr-import-*` workspaces (such as extracted ISO files left
  by interrupted or killed imports) when no import/download jobs are running,
  and removes older temporary directories from DAT imports, backups and
  restores. If an import is active it defers and retries later. The
  `cleanup_temp` management command uses the same cleanup implementation.

## [0.26.1] - 2026-12-29

### Fixed

- Folder imports now keep reporting activity while packing/compressing files
  and while `chdman` is creating CHD images, so slow PS2/DVD compression no
  longer gets falsely marked as stalled. CHD create/extract now uses a
  configurable `PRESERVARR_CHD_TIMEOUT` limit (4 hours by default) instead of
  the previous 30-minute hard limit.

- Replacing DAT entries no longer deletes them through Django's per-row
  `post_delete` signal receiver or inside one giant transaction. Large DATs
  such as TDC (millions of file rows) are now deleted and inserted in small
  committed chunks, preventing long SQLite write locks (`database is locked`)
  and PostgreSQL deadlocks while other background workers continue running.
- DOS/TDC synchronisation is much faster and responsive to cancellation:
  - SQLite uses a raw `executemany` batch insert path with deferred WAL
    checkpoints and larger page cache/mmap settings (`PRESERVARR_SQLITE_CACHE_MB`,
    `PRESERVARR_SQLITE_MMAP_MB`).
  - A stored DAT filter signature lets catalogue resets reuse unchanged DAT
    entries without reimporting millions of rows, and a stored catalogue
    selection signature skips redundant 1G1R selection updates.
  - Daily TDC updates diff package signatures and replace only added, removed
    or changed packages instead of rebuilding the whole catalogue.
  - TDC sync skips clone-list normalisation and title grouping scans when
    there is no clone mapping or explicit clone relation, reads distinct TDC
    package names from the covering index, and stops between chunks when the
    background job is cancelled.
- Non-Latin title normalisation (CJK, Cyrillic, Hebrew, etc.) now preserves
  Unicode characters instead of collapsing to an empty key, stopping DOS/TDC
  catalogue syncs from recreating hundreds of same-titled games every time.

## [0.26.0] - 2026-12-29

### Added

- DOS now lets each platform choose its DAT source: **Total DOS Collection
  (TDC)** is the default, with **PureDOS** (including its supplemental DATs)
  and **Libretro** available as alternatives. TDC daily ZIP archives are
  extracted and parsed from DOSCenter text DATs, and stale supplemental DAT
  rows are removed when switching sources.
- Added a **Filter non-game TDC entries** option to DOS platform settings
  (enabled by default). It excludes TDC packages tagged as cracks, trainers,
  manuals, documentation, applications, utilities, codes, maps, walkthroughs,
  guides and similar extras at catalogue ingestion, so they do not appear in
  scans, matching, downloads or playlists. Changing the option queues a
  catalogue reset and rebuild.

### Changed

- Changing the DOS DAT source or TDC non-game filter queues a catalogue
  reset and shows a warning that game counts can change abruptly. ROM files
  on disk are never deleted.

### Fixed

- PostgreSQL backup restore tests no longer reuse a terminated connection
  from Django's `psycopg_pool`; restore now closes the pool before and after
  `pg_restore`, so the follow-up migration runs on a fresh connection.

## [0.25.0] - 2026-12-29

### Added

- PostgreSQL now uses Django's built-in `psycopg_pool` connection pool by
  default (`PRESERVARR_DB_POOL=true`), reusing connections while capping
  sessions to 1–8 connections per Gunicorn worker. New
  `PRESERVARR_DB_POOL_*` settings control the pool size, timeout, idle time
  and connection lifetime. Set `PRESERVARR_DB_POOL=false` to return to
  per-thread connections; `PRESERVARR_DB_CONN_MAX_AGE` then defaults to `0`.

### Fixed

- Background task reports are now written to the server log (`Logs`) as well
  as sent as notifications, including start, completion, cancellation and
  error details. DAT syncs also log each platform's outcome and the full
  summary/error report.
- XML DAT parsing now tolerates unescaped ampersands in upstream catalogues
  such as PureDOS, which previously failed DOS DAT synchronisation with
  `not well-formed (invalid token)`.
- PostgreSQL connections are now released when background worker iterations
  and search executor threads finish, instead of being kept open by each
  long-lived thread.

## [0.24.1] - 2026-12-28

### Fixed

- The platform catalogue page no longer runs an extra query for the deleted
  games count; it is annotated on the platform query so the page stays within
  the query-count regression guard.

### Changed

- CI test and security workflows no longer run on every commit or pull
  request. Tests run on release tags and manual dispatch; security runs on
  release tags, the weekly schedule and manual dispatch.

## [0.24.0] - 2026-12-28

### Added

- DOS now uses the PureDOS multi-file DAT catalogues (`PureDOSDAT.xml` plus
  Digital, Installation, Language, Misc, Freeware, Mods and Adult variants), so
  every expected file of a DOS game package is tracked instead of a single
  launchable entry.
- Added the No-Intro PlayStation 3 (PSN) supplemental DAT catalogue.
- Added platform extensions and migrations for PS3/PSP/PS Vita containers and
  for formats exposed by the reviewed DAT sources (`.pkg`, `.pbp`, `.wad`,
  `.qd`, `.sgx`, `.tgc`, `.nib`, `.g64`, and other previously missing formats).
- Added official No-Intro/Redump sources for PSP Minis, Nintendo DSi, Wii U,
  Xbox 360, Nintendo 3DS and New Nintendo 3DS, plus current GameTDB paths for
  Switch and Xbox 360/Wii U source cleanup migrations.

### Changed

- Refreshed Python dependency minimums and merged the Dependabot updates:
  Django 5.2.20, django-filter 26.2, py7zr 1.1.5, python-dotenv 1.2.5,
  psycopg 3.3.11, rcssmin/rjsmin 1.3.0, webauthn 3.1.0 and pip-audit 2.10.1.
- Replaced the stale Libretro PlayStation Minis stub with the official
  No-Intro Decrypted Minis catalogue (553 games) and its Encrypted (PKG)
  supplemental catalogue.
- Replaced the mislabeled Nintendo DSi Digital primary with the official DSi
  cartridge DATs and kept DSiWare Digital/Encrypted as supplemental sources.
- Migrated Wii U and Xbox 360 to current official Redump disc catalogues and
  removed non-playable NUS/content-chunk extras.
- Migrated Nintendo 3DS and New Nintendo 3DS to current official No-Intro
  cartridge DATs, keeping only playable digital catalogues and removing stale
  or misassigned extras.
- Aligned platform extensions with their DAT formats and removed orphan DAT
  sources that had no corresponding catalogue platform.

### Removed

- Deleted the temporary `ToDo.md` and `TODO.md` tracking files.

## [0.23.0] - 2026-12-28

### Added

- Games deleted by the user are recorded in a per-platform exclusion list so
  DAT updates and RomM syncs do not add them back. A new **Deleted games** page
  on each platform lists the excluded games and allows restoring them to the
  catalogue.

### Removed

- Deleted the standalone `platforms.md` reference file, which is not part of
  the application.

## [0.22.0] - 2026-12-28

### Added

- Every predefined platform now has file extensions, a description and real
  platform artwork instead of generated initials. Icons and illustrations are
  sourced from the RomM set, Wikipedia/Wikimedia, RetroArch Assets, HVR88
  Monochrome Gaming Logos and the LaunchBox community icon pack, with original
  flat vectors for obscure systems that have no public asset.
- Added `platforms.md`, a guide classifying the catalogue by practical PC
  emulation support and listing recommended emulators or cores.

### Changed

- Reduced the predefined catalogue from 454 to 339 platforms by removing media
  players, mobile operating systems, cloud services, apps/engines and other
  platforms that are not emulable or have no practical PC emulator.
- `sync_catalog()` now removes obsolete platforms from existing installations
  when they are unmanaged or have no library data, and keeps extensions,
  descriptions and artwork aligned for the remaining platforms.

### Fixed

- Replaced placeholder and unsuitable platform images (including photos of
  people and unrelated screenshots) with clean platform artwork, logos and
  isolated hardware illustrations suitable for the interface.

## [0.21.8] - 2026-12-27

### Fixed

- Folder import progress now shows the live `X of Y` counter as the first line
  of the progress panel, separate from the summary counters, and updates it
  correctly in every language (for example `X de Y` in Spanish).

## [0.21.7] - 2026-12-27

### Fixed

- The unified catalogue filters (1G1R and version grouping) are now persisted
  on the cached DAT entries and enforced by every import, download, scan,
  matching and verification flow. DAT entries excluded by the active region
  priority or version rules are ignored instead of being resolved to another
  regional game or stored as unmatched library files.
- Changing the 1G1R settings or reapplying filters now updates the filtered
  database selection without modifying the DAT files, and rescans clean up
  stale unmatched rows for excluded entries.
- Split the DAT catalogue selection migration so PostgreSQL upgrades create
  the new index before updating rows, avoiding pending trigger errors.

## [0.21.6] - 2026-12-27

### Added

- The platform rename preview now filters files by status (all, will be
  renamed, already correct, conflict or file not found), and applying renames
  streams per-file progress instead of waiting for the whole batch.
- Folder imports now show live counters for imported, skipped, duplicate,
  unmatched, failed and auto-completed sets. Import history columns also
  include duplicates and auto-completed.

### Fixed

- Folder import history now keeps one row per action (file, platform and game)
  instead of deduplicating by source path, so a shared archive remains visible
  for every game it supplied. Retrying a failed action replaces only that
  action's row.
- Interrupted folder imports now resume from a dedicated per-job completed-path
  checkpoint. A shared file interrupted partway through is retried, failed
  paths are not checkpointed, and legacy processed history rows no longer skip
  files. Checkpoints are removed after a successful import.
- Auto-completed incomplete sets are now reported by folder imports through
  the live counters and final summary.

## [0.21.5] - 2026-12-27

### Fixed

- Adding new members to an existing Arcade ZIP no longer decompresses and
  recompresses every existing member by default. The archive is copied to a
  temporary file, only the new members are appended, and the result atomically
  replaces the original. Replacing existing members or enabling the new
  `Recompress ZIP archives on add` setting keeps the full rebuild behaviour.
- Batch additions from a partial ZIP now update the destination archive once
  instead of rewriting or recompressing the growing archive for every member.

## [0.21.4] - 2026-12-26

### Fixed

- Folder imports that fan out a shared archive to many games now report
  progress for each target game. This keeps the stall watchdog from marking a
  long but active multi-game import as failed after 900 seconds.

## [0.21.3] - 2026-12-26

### Changed

- Folder imports of shared ROM sets now keep the intended fan-out to every
  matching game while loading only the required DAT entry columns and caching
  DAT-entry-to-game resolution. Large shared sets such as `aristmk6.zip` no
  longer repeat thousands of model and game lookups during import.

## [0.21.2] - 2026-12-26

### Changed

- Multi-disc `.m3u` playlists are now generated and updated from indexed
  `GameFile` rows after files are indexed, instead of listing destination
  directories during every import. Folder imports refresh playlists once per
  batch for affected games.

### Fixed

- Folder imports no longer perform an O(N²) directory scan for non-disc files,
  which caused long stalls on large libraries and network shares.
- Folder imports now show the file currently being processed and mark the job
  as failed with the last active file if no progress occurs for
  `PRESERVARR_IMPORT_STALL_SECONDS` (default `900`), instead of remaining
  silently stuck as running.

## [0.21.1] - 2026-12-26

### Changed

- Reduced peak memory use during DAT imports and Arcade catalogue syncs:
  DAT entries and MAME machines are now created in bounded batches, clone-group
  refreshes load only the required columns, and Arcade catalogue sync reads
  only the machine fields it needs while avoiding a duplicate machine load.

## [0.21.0] - 2026-12-26

### Added

- Added database indexes on saved DAT entries and machines (`rom_name`,
  `is_disk`, `variant_group` and `cloneof`) so runtime lookups use indexed
  SQLite/PostgreSQL queries instead of loading full DAT tables into memory.

### Changed

- DAT-backed runtime flows now use targeted database searches with bounded
  per-platform caches for every platform, including verification, scans,
  imports, incomplete-set detection, duplicate and rename plans and indexer
  searches. Arcade scanning and verification no longer load the full MAME DAT,
  and non-Arcade platforms no longer build full in-memory DAT indexes.
- Arcade integrity checks now batch required CHD disks and samples from stored
  machine/disk metadata. Folder imports cache MAME ROM extensions and reuse
  targeted resolvers without reparsing the full DAT.
- CRC and ROM lookups now try exact indexed matches before falling back to
  case-insensitive queries.

### Removed

- Removed the unused full-DAT resolver loader (`MameSetResolver.from_dat_file`)
  and the legacy in-memory `DatIndex` maps and helpers. Runtime DAT access now
  goes through database-backed lookups only.

## [0.20.1] - 2026-12-24

### Fixed

- Catalogue reset scan jobs no longer fail on PostgreSQL while advancing the
  reset orchestrator: the locked job query no longer joins the nullable user
  relation, avoiding `FOR UPDATE cannot be applied to the nullable side of an
  outer join`.

## [0.20.0] - 2026-12-24

### Changed

- Resetting a platform catalogue or every catalogue now clears the catalogue,
  queues the same background DAT update used by **Update DATs** (forcing the
  DAT re-import), and once that finishes queues the normal per-platform full
  library scan jobs. The reset no longer runs its own blocking download/scan
  loop, so each phase shows its own progress, can use multiple workers and
  keeps catalog/rescan behavior consistent with the regular buttons.

## [0.19.0] - 2026-12-24

### Added

- Owned Arcade sets and multi-part releases that are missing files are now
  detected automatically after scans, imports and DAT syncs. Platform cards and
  game listings show the incomplete-set count and badge, and the game detail
  lists the missing files or parts with a **Complete from owned games** action.
- Owned sets can now be completed physically from another owned game in the
  same clone family, copying missing ZIP members without discarding existing
  members, as well as missing CHDs, samples and multi-part files. Completion can
  run manually from the game detail or automatically when the platform enables
  **Auto-complete sets from owned clones**.
- Platform settings now include **Detect incomplete sets**, **Auto-complete
  sets from owned clones** and **Show MAME set badge**, so detection,
  completion and the Arcade romset badge can be controlled per platform from
  the UI.
- Arcade platforms now show a romset badge (`Set: <layout> · MAME <version>`)
  in the managed platforms list, the Games section platform cards, the platform
  detail page and the Arcade game listing. Clicking the badge where it is
  interactive opens a confirmation modal to change the MAME set layout without
  modifying or deleting library ROM files.
- Platform detail pages now support resetting only that platform's catalogue
  (DAT download and library rescan) without affecting other platforms.

### Changed

- Platform detail pages now use the same breadcrumb and compact icon-button /
  action-menu layout as the games listings: "Browse games" and "Edit" remain
  visible as icon buttons with tooltips, while RomM sync, DAT import, catalogue
  reset and stop managing live in the "More actions" menu.
- The platform catalog now uses the same platform cards and toolbar layout as
  the managed platforms page, with aligned managed/available counts.
- The platforms page now uses the same platform-card grid as the Games section
  (banner, progress bar, owned/missing/downloading stats and live updates via
  the shared platform stream), with the management actions kept in a compact
  footer.
- The platforms page now follows the same compact page-actions layout: Update
  DATs and Platform catalog (with the available-platform count) remain visible
  as icon buttons with tooltips, while Reset catalogue, Sync from RomM and DAT
  coverage live in the "More actions" menu.

### Fixed

- Multi-region titles such as `(Japan, Europe)` now consider every tagged
  region when applying 1G1R priority, so releases whose first tag is not in the
  priority list (for example PSP `28 Weeks Later (Japan, Europe)` with Europe
  in the priority and Japan excluded) are no longer dropped.

## [0.18.1] - 2026-12-23

### Fixed

- Docker images now include the PostgreSQL 18 client tools (`pg_dump` and
  `pg_restore`) so PostgreSQL backups work against PostgreSQL 18 servers.
- DAT catalogues no longer delete and recreate the same games on every update
  when multi-disc releases, edition titles, or titles containing words such as
  "Part 2" are present.
- Multi-part releases now use one grouping and filtering flow everywhere:
  discs, disks, sides, tapes and parts belong to one logical game, but each
  part is a separate required piece, so the game is only complete when all are
  present. Regional variants and revisions still compete and the highest
  revision wins. Part markers such as `Disk`/`Disc`, compound tags and content
  labels are recognised consistently by catalogue sync, imports, duplicates and
  downloads.

### Changed

- DAT update notifications now report added and removed game counts per
  platform, as well as the platform error details when a sync fails.

## [0.18.0] - 2026-12-23

### Added

- Folder imports now have their own configurable timeout,
  `PRESERVARR_IMPORT_TIMEOUT_HOURS` (default `24`), while other background
  jobs keep `PRESERVARR_STALE_JOB_HOURS` (default `6`).

### Fixed

- The importer page now shows the reason a folder import failed or was
  stopped, both in the progress panel and in the import history, and
  notifications for import jobs open that import instead of the indexers
  list.

## [0.17.1] - 2026-12-22

### Fixed

- Download queue items marked as skipped now show the reason in the queue
  (for example, the destination file already exists or the ROM member already
  exists in the set) instead of leaving the detail blank.

### Changed

- Updated dependencies: djangorestframework 3.18.3, lz4 4.4.5,
  python-dotenv 1.2.4, beautifulsoup4 4.15.0 and, for development,
  ruff 0.17.8.

## [0.17.0] - 2026-12-22

### Added

- Added `python manage.py migrate_sqlite_to_postgres --source <db.sqlite3>`
  to copy an existing SQLite installation into PostgreSQL, preserving users,
  settings, catalogue, history and IDs while rebuilding full-text search and
  resetting sequences. The README documents the Docker and host workflow.

### Changed

- Download queue automatic retries now stop after five attempts and only apply
  to transient failures. Permanent failures (DAT/CRC mismatches, files not in
  the expected set, unsupported sources or missing tools) and already-existing
  destinations are no longer retried automatically; missing or damaged files
  and client/network errors continue to be retried with progressive backoff.

## [0.16.2] - 2026-12-19

### Changed

- Replaced the letter-based brand mark and favicon with a ROM cartridge
  icon featuring the preservation check badge.

## [0.16.1] - 2026-12-19

### Added

- MAME version/layout preview and apply operations now run as resumable
  background jobs instead of blocking the HTTP request (preventing 504
  timeouts). The preview page shows a progress screen while the DAT package is
  fetched/parsed and redirects to the impact report when ready; confirming the
  update queues the apply job, returns immediately and sends a notification on
  completion.

### Fixed

- Large qBittorrent responses (for example torrent listings or file lists of
  very large torrents) no longer fail with the generic 16 MiB response limit.
  They now use the configurable `PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES`
  setting, defaulting to 128 MiB.

## [0.16.0] - 2026-12-19

### Added

- MAME audio samples are now managed as part of Arcade sets: `<sample>`
  entries and `sampleof` are parsed/persisted, `samples/<sampleof>.zip` packs
  are verified by required sample names (missing/extra detection), imported
  directly or from folders, renamed canonical and shown in the game detail and
  integrity issues. A missing sample pack marks the set incomplete.
- Optional **Deep CHD verification** (`Platform.mame_chd_deep_verify`, off by
  default): when enabled, `chdman verify` runs in addition to the fast CHD
  header SHA1/MD5 check, avoiding extra I/O during normal scans.
- MAME game detail rendering now uses targeted per-machine DAT queries
  instead of loading every entry of the full MAME DAT on each request, greatly
  reducing database work and response time for large Arcade catalogues.
- MAME `merged` sets are now supported alongside `non-merged` and `split`:
  parent and clone ROMs are combined in the parent archive, shared `merge`
  entries are stored once, and BIOS/device/`romof` archives remain external
  dependencies. Parent ZIP verification validates the whole family, clone
  catalogue entries resolve to the parent archive and completeness, imports,
  folder imports, search, renaming and CHD storage all use the parent short
  name. Includes platform layout selector/migration and full regression tests.
- MAME CHD disk images are now part of the Arcade set: required `disk`
  entries are verified from the CHD header SHA1/MD5 via `chdman info` (fast,
  without extracting the image), persisted as set members, and stored in the
  standard `<short_name>/<disk_name>.chd` layout. Missing or hash-mismatched
  CHD files mark the set incomplete/invalid, appear in the game detail and
  integrity issues, are targeted by interactive/automatic search, and are
  handled by direct/folder imports and canonical renaming. Software lists
  remain out of scope.
- Arcade/MAME management is complete: the game detail page now shows an
  overall set completeness badge, pinned MAME version and layout, required/
  optional/`nodump`/disc member counts, visible missing/mismatched/extra/
  unknown member lists and per-file member states, while the integrity page
  displays MAME version/layout and missing/extra/hash/size metadata for set
  issues. The Spanish translation catalogue was fully updated and compiled for
  the new Arcade UI and messages, the README now documents the versioned MAME
  workflow, layouts, verification, imports/search/rename/duplicates and the
  explicit out-of-scope resources (software lists), and
  regression tests cover version changes without deleting
  library files, clones, incomplete/extra sets, migration, integrity metadata
  and translated UI labels.
- Arcade sets can now be imported as complete ZIPs or built from loose ROMs:
  complete archives are installed unchanged as `<short_name>.zip`, while
  individual ROMs (including `non-merged` BIOS/device members) are accumulated
  into that canonical ZIP until the set is complete. Partial sets stay invalid
  and never count as complete games, and folder imports recognise both whole
  Arcade archives and loose member files. Searches for incomplete Arcade sets
  are enabled and target the specific missing ROM names (or a full set),
  rejecting releases for members already present, and automatic selection and
  manual downloads follow the same rule. Renaming an Arcade ZIP targets
  `<short_name>.zip` without modifying its members, and Arcade duplicate
  cleanup only treats exact copies of the same set (identical ZIP members or
  file bytes) as duplicates.
- Arcade ZIP sets are now verified as a whole against the pinned MAME DAT:
  every member is inspected and compared by name, size, CRC32 and
  MD5/SHA1 against `MameSetResolver` for the platform's `non-merged` or
  `split` layout. Inspected members and their states (`GameFileMember`,
  `library.0009`) are persisted for missing, extra, hash/size mismatch,
  `nodump`, optional missing and unknown/incompatible-version machines,
  keeping `nodump` and optional omissions valid. Integrity scans refresh the
  same member rows, report missing Arcade members separately, include set
  metadata in issues, and match Arcade files against `short_name` rather than
  the descriptive title. The game detail page shows set completeness, member
  counts and each member's status/details. Software lists remain explicitly
  out of scope.
- Arcade now builds a MAME catalogue with one game per runnable machine,
  identified by `short_name` (`games.0012`, unique per platform) and displaying
  the MAME `description` as its title; the expected archive is
  `<short_name>.zip`. BIOS and device machines are excluded from the catalogue
  and shown as dependencies alongside parent links, `nodump`/`baddump` and
  optional file states in the game detail page. Clones remain separate games:
  Arcade ignores 1G1R, regional grouping and revision grouping, and matching,
  renaming and helper lookups resolve by `short_name`. Legacy Libretro Arcade
  catalogues are migrated with a non-destructive preview of unambiguous
  game/file associations; preserved games keep their metadata, status and
  linked files while unmatched files remain indexed as unmatched without
  deleting anything. Arcade duplicate clean-up only reports exact copies of the
  same set/file and never merges clones or similar variants.
- MAME ListXML/DAT machine metadata is now parsed and persisted separately
  from individual files: machine description, year, manufacturer, clone/parent
  links, BIOS/device flags, runnable state, device references and source file,
  plus per-file `merge`, `optional`, `status`, disk flag and MAME region. This
  is the first step towards complete Arcade set management; existing catalogue,
  scanning and duplicate flows are unchanged.
- Added a shared MAME set resolver (`apps/dats/mame_sets.py`) that computes the
  exact expected ZIP members for `non-merged` and `split` layouts, including
  shared parent/BIOS ROM aliases, optional/`nodump` state, embedded device ROMs
  for self-contained sets, external dependencies for split sets, and filename
  conflict reporting. CHD/disk files are listed separately and excluded from the
  ZIP until the CHD phase. Catalogue, scanning and duplicate flows are still
  unchanged.
- Arcade now has a versioned MAME DAT source. The MAME page of progetto-SNAPS
  is parsed for available versions/dates, the selected version's `.7z` package
  is downloaded with a size limit, the full `DATs/MAME <version>.dat` member is
  extracted with `py7zr`, verified by SHA-256 and cached per version without
  removing previously cached versions. Platforms store a pinned
  `mame_version`, `set_layout` (`non-merged` default or `split`) and MAME DAT
  source (progetto-SNAPS, custom URL or manual upload), editable from the
  platform form/detail page.
- The Arcade platform page adds a MAME catalogue panel with version/layout
  selection, a notice when a newer progetto-SNAPS version exists, impact
  preview before confirming a version/layout change, custom DAT/ListXML URL
  import with conditional downloads, and manual DAT/XML upload. Version
  changes never modify or delete library files. A local MAME ListXML generated
  with `mame -listxml` can be imported with the new `import_mame_xml` command
  (Preservarr never executes MAME). The XML parser now also recognises MAME
  Logiqx `<datafile>` DATs containing `<machine>` entries.

## [0.15.8] - 2026-12-17

### Added

- The duplicate cleanup modal now lets you choose which duplicate entries to
  delete with per-row checkboxes (all selected by default) plus a select-all
  control. Each row also has an **Ignore** action that persists the skipped
  duplicate (`IgnoredDuplicate`) so future previews leave it alone; ignored
  keys remain stable when the region priority is changed.

### Fixed

- Duplicate cleanup now resolves each indexed file against its own catalogue
  game first, takes the file format/extension into account, and groups every
  ROM file of a multi-file game (for example arcade sets) as one release.
  Different games sharing a ROM filename or CRC, or different formats, are no
  longer reported as duplicates.
- Region priority now always wins before revision/version quality in 1G1R
  selection and duplicate cleanup, so a preferred region such as Spain is kept
  over a lower-priority USA release even when the USA entry is a final build
  and the preferred region has a revision.

## [0.15.7] - 2026-12-17

### Fixed

- Multi-part releases now allow downloading and automatically searching missing
  discs/sides (`Disc 2`, `Side B`, `Tape 2`, etc.) when the game already has
  another part, including owned incomplete games in the platform auto-search
  and search actions in the game detail/listing. Duplicate cleanup removes
  repeated copies of the same part while keeping the other parts of the set.

### Changed

- Centralised DAT access in a shared index (`apps/dats/index.py`) used by
  duplicate cleanup, renaming, playlists, import verification, indexers and
  RomM matching. Clone lists, P/C `cloneof` links, title normalization and
  disc/side/part markers now resolve through the same lookup rules, and
  game matching shares one precedence implementation.
- The shared DAT index is cached per platform and invalidated by DAT/clone-list
  changes (signals and sync/import), so repeated searches, imports and
  verification reuse the same in-memory lookup instead of rescanning entries.
- Added cross-flow contract tests for accents, punctuation, edition tags,
  localized P/C clones and multi-part markers across DAT resolution, catalogue
  matching, folder import, duplicate cleanup and downloads.

## [0.15.6] - 2026-12-17

### Changed

- Game identity is now shared across the whole application: title, part
  (`Disc`/`Side`/`Tape`/`Part`), clone and region normalization live in the
  common title helpers, and listings, imports, downloads, exports, duplicate
  cleanup and playlists all use the same filtered game list and part detection.
  Plain suffixes such as `- Side A` now normalize consistently with `(Side A)`,
  and accent folding is shared by catalogue, cover and metadata matching.

## [0.15.5] - 2026-12-17

### Fixed

- Duplicate cleanup now recognizes `Side A` / `Side B` and compound part tags
  such as `(Tape 1 of 2 Side A)` or `(Disk 1 of 2 Side B)` in both file names
  and DAT entries, keeping all sides of a release together instead of deleting
  one as a duplicate, including when P/C `cloneof` links them.

## [0.15.4] - 2026-12-17

### Fixed

- Duplicate cleanup no longer deletes another disc of a multi-disc set or a
  different game. Clone-list lookup now preserves disc and edition tags so
  `(Disc 1)` and `(Disc 2)` do not collide, `cloneof`/`variant_group` metadata
  groups localized and parent/clone releases, and verified CHD track labels
  such as `Track 1` no longer replace the real disc filename.

## [0.15.3] - 2026-12-17

### Changed

- Duplicate cleanup now streams deletion progress to the modal, showing a
  progress bar, the current file and the running file count instead of
  keeping the page busy until every duplicate is removed.

## [0.15.2] - 2026-12-17

### Fixed

- **Remove duplicates** now also cleans duplicate files linked to the same
  catalogue game, not only separate duplicate Game rows. Regional variants,
  revisions, prototypes and exact duplicate payloads attached to one game are
  ranked with the active 1G1R region order and version rules, keeping the
  preferred file(s) and every disc of a multi-disc set. The preview lists the
  exact files to delete from disk.

## [0.15.1] - 2026-12-17

### Added

- **Remove duplicates** action in the platform catalogue's More actions
  menu. It opens a preview listing each lower-priority duplicate release
  (regional variants, prototypes and revisions), the preferred keeper for
  each game and the exact files that will be deleted with their total size.
  Only after confirmation are the duplicate files removed from disk and the
  duplicate catalogue entries deleted; priority follows the active 1G1R
  region order and version grouping rules.

### Fixed

- Folder imports now record the reason when a file is skipped because its
  destination already exists, instead of leaving the history message empty.
- Health check job-failure details now serialize `created_at` as an ISO 8601
  string so the health payload is JSON-compatible.
- 1G1R selection now prefers the regional variant that already has files on
  disk over a missing release from a higher-priority region. Version grouping
  also collapses revisions from different regions when 1G1R is active, and the
  folder importer skips another revision/version of a game that is already
  owned (still allowing missing discs of a multi-disc set). Previously an
  owned Europe or prototype release could be hidden while the importer
  accepted a different region, prototype or revision of the same game,
  creating a duplicate.

## [0.15.0] - 2026-12-15

### Added

- Bounded, time-limited import history: `ImportItem` now records a
  `destination` and the real per-file actions (`imported`, `skipped`, `failed`,
  `moved`, `renamed`) with their source path, destination, game, platform and
  message. Ignored folder-import results (`unmatched`, `duplicate` and
  preview-only `ready` entries) are no longer stored per file; only aggregate
  counters remain. Entries are pruned after
  `PRESERVARR_IMPORT_HISTORY_DAYS` (default 90, `0` disables pruning) by the
  scheduled `import_history_cleanup` task and the
  `cleanup_import_history` management command (`--days`, `--dry-run`).
- Periodic SQLite `ANALYZE` task (`sqlite_analyze`), enabled by default only on
  SQLite and scheduled weekly (`PRESERVARR_SQLITE_ANALYZE`,
  `PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS=168`). It defers itself every
  15 minutes while background jobs are queued or running and can be disabled
  or rescheduled from Settings → Scheduled tasks.
- Configurable SQLite WAL limits: `PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT`
  (default 1000 pages) and `PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB`
  (default 64 MiB), plus documented recovery with
  `PRAGMA wal_checkpoint(TRUNCATE)` and `PRAGMA integrity_check`.
- `ImportItem` model storing per-file folder-import results in normalized rows
  linked to the job, with a `processed` flag used as the resume checkpoint.

### Changed

- The Docker image now uses Python 3.15, and dependencies were refreshed
  (`drf-spectacular` 0.30, `gunicorn` 27.0.1, `webauthn` 3.0.1 and `psycopg`
  3.3.10).
- Folder imports resolve each file's DAT entry and catalogue game with
  targeted CRC/title queries through the existing indexes instead of loading
  the full platform DAT and catalogue indexes into memory. Verification uses a
  lazy CRC verifier with a small bounded cache, and catalogue matching uses
  stored normalized title columns (`match_variant_title`,
  `match_release_title`, `match_loose_title`), so memory scales with the
  current file rather than the whole catalogue. Standalone download imports
  without a prior CRC search keep the full per-platform fallback cache.
- Imports now index only the destination files they wrote (`index_library_files`)
  instead of rescanning the whole platform after every downloaded file or
  folder-import batch. Unrelated library files are left untouched, and the
  importer's cached verifier and catalogue index are reused.
- Folder imports pass the already matched DAT entry/payload to
  `import_source()`, select only the matched member from ZIP/7z archives, and
  create the temporary import workspace only when nested archives, CHD
  tooling or other fallbacks need it.
- Import packing now streams archive members and disc images through the
  compressors in bounded chunks. ZIP/7z members are decompressed on demand and
  compressed directly into the destination archive or CSO/ZSO image without a
  full temporary extraction; ZIP/py7z CRC failures remove the partial
  destination. CSO/ZSO readers stream ISO blocks directly, and sources already
  in the destination format (same-named ZIP/7z archives, CSO, ZSO and CHD) are
  copied without recompressing them.
- 7z handling now uses `py7zr` only; the external 7-Zip command line helper,
  its tests and the `7zip` package from the Docker image were removed.
  Unsupported 7z filters fail with a clear message asking to extract the
  archive manually.
- The importer UI filters, counts and paginates `ImportItem` rows in SQL
  (including destination search and `moved`/`renamed` actions), and legacy
  import jobs containing JSON item lists are removed by migration.
- `job.data` for folder imports now keeps only parameters and counters; file
  results are flushed to `ImportItem` rows in batches (100 items or 1 second)
  instead of rewriting the whole JSON blob for each file.

### Removed

- The external 7-Zip CLI helper (`apps/library/sevenzip.py`) and the `7zip`
  Docker package.

### Fixed

- Folder imports no longer trigger quadratic `BackgroundJob.data` rewrites,
  preventing runaway SQLite WAL growth on large imports.

## [0.14.2] - 2026-12-14

### Fixed

- 7z archives using filters not implemented by py7zr (such as BCJ2) are now
  extracted with the official 7-Zip command line tool, which is included in
  the Docker image; py7zr remains the fallback.

## [0.14.1] - 2026-12-14

### Fixed

- The folder importer now lists files with no DAT match (**Unmatched**) instead
  of hiding them, and reports unreadable archives as failed entries.
- Symlinked files inside local import folders are imported again; symlinks
  inside uploaded archives remain rejected.

## [0.14.0] - 2026-12-14

### Added

- Ruff configuration, a `make lint` target and a lint step in CI, with import
  order and unused-import cleanup across the project.
- `cleanup_temp` management command and `make clean-temp` to remove stale
  temporary directories left by interrupted imports, DAT downloads, backups or
  restores.
- `requirements-dev.txt` for development-only tooling.
- `PRESERVARR_SQL_LOG` to log every SQL statement at DEBUG level during
  development profiling.
- Query-count regression tests for history, download queue, files and the
  dashboard, plus tests for the heavy-job scheduling limit.
- `Permissions-Policy` and `Content-Security-Policy-Report-Only` headers, with
  `PRESERVARR_CSP_REPORT_ONLY=false` to enforce the CSP. Nginx now sends the
  same security headers for `/static/` and `/media/`.
- Outbound URL validation and bounded downloads: http/https only, host/port
  checks, validated redirects, explicit timeout fallback,
  `PRESERVARR_MAX_RESPONSE_BYTES` and `PRESERVARR_MAX_DOWNLOAD_BYTES`.
  Internal/LAN targets remain allowed by default;
  `PRESERVARR_STRICT_OUTBOUND_URLS=true` opts into blocking private, loopback
  and link-local addresses.
- Dependabot configuration, `pip-audit` development dependency, `make audit`
  and a scheduled **Security** GitHub Actions workflow.
- `PRESERVARR_SESSION_AGE_HOURS` to configure persistent session lifetime
  (14 days by default). Password changes/resets, 2FA and passkey changes now
  invalidate other sessions and rotate the current session key; deactivating a
  user also signs them out.
- Public `/health/live` and `/health/ready` probes (database, cache and data
  directory checks), usable with or without a trailing slash; Compose's
  healthcheck now uses `/health/ready/`.
- Upload/import and cover validation limits: backup uploads, DAT and clone-list
  files have size/format checks; ZIP/7z expansion is capped by
  `PRESERVARR_MAX_IMPORT_BYTES` and `PRESERVARR_MAX_ARCHIVE_MEMBERS`; downloaded
  covers are limited by `PRESERVARR_MAX_COVER_BYTES`,
  `PRESERVARR_MAX_COVER_PIXELS` and image signature/MIME validation.
- API key rotation from Settings, preserving name/scope/expiry and clearing
  usage metadata; API keys now record and display last-use time, client IP and
  origin/referrer.
- Background jobs now record duration, processed files and processed bytes;
  the Metrics page shows recent job performance.

### Changed

- The default number of background workers is now `5` in the settings, matching
  Compose and `.env.example`, so several tasks can run without blocking the
  queue as easily.
- Documented the Docker Compose v2.24+ requirement for the development overlay
  and clarified that the project uses Django's test runner rather than pytest.
- IO-heavy background jobs (scans, imports, downloads, DAT updates, backups)
  are limited by `PRESERVARR_HEAVY_WORKERS` (default `1`) so they cannot occupy
  every queue worker and starve quick tasks.
- Dashboard statistics are computed with a single game aggregate and cached
  for 60 seconds under the catalogue revision; the recent-games panel now
  paginates the queryset directly instead of loading 100 rows into memory.
- Indexer base URLs and webhook URLs are stored as plain strings validated by
  the shared outbound policy, so single-label internal hosts such as
  `http://gluetun:8888` are accepted.
- The container now runs Nginx and Gunicorn as an unprivileged user (UID/GID
  1000 by default, overridable with `PRESERVARR_UID`/`PRESERVARR_GID`), drops
  all capabilities and enables `no-new-privileges` in Compose, uses `umask 027`
  and mode `750` for the top-level data directory, and keeps Nginx temp files
  under `/tmp/nginx`.
- Added indexes on `Game(status, monitored)` and
  `GameFile(game, ignored, relative_path)` / `relative_path` to support the
  dashboard aggregates and the file list ordering.
- `DJANGO_DEBUG` now defaults to `false`. Outside DEBUG, startup fails with a
  clear error if `DJANGO_SECRET_KEY` is empty or still a placeholder; local
  development must set `DJANGO_DEBUG=true` (`.env.example` does).

### Removed

- API key authentication through the `?apikey=` query parameter. Keys are now
  accepted only in the `X-Api-Key` header to avoid leaking them in logs,
  browser history and referrers.

### Fixed

- The **Preview renaming** action now uses the original DAT ROM name for each
  matched file instead of the catalogue game title, so regional and release
  tags are preserved and files are no longer renamed to an incomplete name.
- `AppSetting` had two `save()` methods; the singleton `pk = 1` enforcement is
  now part of the active override, so a settings row cannot be saved under a
  different primary key.
- Download reconciliation no longer runs a `files.exists()` query per
  downloading game; the file presence is loaded in one query.
- Import archives reject 7z members with absolute or `..` paths, symlinks are
  skipped during folder imports, PostgreSQL helpers are restricted to
  `pg_dump`/`pg_restore`, and `chdman` spawn errors are reported cleanly.
- Updated Pillow to `>=13.0` and py7zr to `>=1.1.3` to resolve known
  vulnerabilities reported by `pip-audit`, and updated GitHub Actions to
  Node 24-compatible major versions.
- Container builds run `collectstatic` with the development settings only for
  that build step, so the image still builds with no runtime secret configured.

## [0.13.1] - 2026-12-14

### Fixed

- The bulk **Delete files** action now uses a proper confirmation modal and
  always submits the selected games. Static CSS and JS are minified during
  `collectstatic` and emitted with content-hashed filenames, so browsers no
  longer keep stale cached scripts after an update.

## [0.13.0] - 2026-12-14

### Added

- Bulk **Delete files** action for selected games: removes their files from
  disk while keeping the catalogue entries and marking them as missing.
- A **Per page** selector on list pages and the platform game table.
- Tooltips on bulk actions, list controls, import, backup, health, integrity
  and profile buttons to clarify their purpose.

## [0.12.0] - 2026-12-14

### Added

- The platform games table can be sorted by any column: title, region,
  release year, status, verification state or number of files, in ascending
  or descending order.

## [0.11.0] - 2026-12-13

### Added

- **Integrations**: Deluge as an additional torrent client, email webhooks
  using the configured Django mail backend, and `export_metadata` for
  EmulationStation `gamelist.xml` files and RetroArch `.lpl` playlists.
- **Saved views and notification preferences**: list pages can save the
  current search and filters as a personal view, history has event/source
  filters, and each profile can disable health or API-action notifications.
- **Bulk platform actions** can ignore or mark games as missing, and the
  Metrics history can be switched between 7, 30, 90 or 365 days.
- **API documentation and actions**: OpenAPI schema at `/api/v1/schema/`,
  Swagger UI at `/api/v1/docs/`, CRC/MD5/SHA1 filters for games and files, and
  endpoints to queue library scans and folder imports. API actions create an
  `api` notification that is also delivered to configured webhooks.
- **Account security**: WebAuthn passkeys for passwordless sign-in, a
  configurable password policy, cache-backed login and 2FA throttling,
  session device/IP/last-seen details, and an optional setting to require 2FA
  or a passkey for administrators. The requirement is disabled by default.
  OIDC/SSO was intentionally not added.
- **Import workflow**: a configurable watch folder that imports files as they
  appear, preview reports before committing, CRC-based duplicate detection,
  naming rules with an optional `{title}`/`{platform}`/`{region}`/`{dat}`/
  `{original}` pattern, and per-platform import priority. Files imported in
  copy mode are moved to a processed subfolder so they are not imported twice.
- **Multiple DATs per platform**: a primary catalogue plus supplemental
  catalogues for digital releases, title updates, DLC, music and video. The
  catalogue builder merges all entries without pruning supplemental games,
  and verification, importing, metadata, indexer matching and integrity scans
  use every DAT available for the platform. Initial mappings cover Xbox 360,
  Wii U, Wii, Nintendo 3DS, Nintendo DS and PlayStation Portable variants.

## [0.10.0] - 2026-12-13

### Added

- **Historical metrics**: daily snapshots of library size, file count, games by
  status, per-platform growth, download activity and job durations, shown on
  the Metrics page. An optional Prometheus endpoint is available but disabled
  by default; it can require a bearer token. A `snapshot_metrics` management
  command records a snapshot on demand.
- **Library integrity** scans with resumable checkpoints and progress. The
  report detects corrupt or unreadable files, duplicates, files linked to the
  wrong game, unexpected files and missing expected DAT files. Issues can be
  ignored or quarantined instead of deleted. The full scan is available on
  demand and scheduled monthly by default, with the first automatic run one
  interval after installation.

## [0.9.0] - 2026-12-13

### Added

- Expanded automatic DAT coverage with Libretro mappings for PC-8800,
  MSX2+ and PICO-8.
- Administrator **Metrics** page with library status, download queue states,
  background job totals, DAT coverage, webhook deliveries, active users,
  storage roots, largest platforms and recent errors.
- Administrator **Server logs** viewer with file, level and text filters.
  Application logs are written to a rotating file under `data/logs/`, with a
  writable temporary fallback when the data directory is read-only.
- Full-instance **backups and restore** for administrators. Archives include
  the database in its native format (SQLite backup file or PostgreSQL
  `pg_dump`), cover art, DAT files and clone lists. Backups can be scheduled,
  downloaded, pruned by retention and restored from the web interface after
  validation, with an automatic safety copy. A `backup` management command
  covers CLI and external cron use.
- **Health checks and alerts**: low disk space, repeated job failures, stale
  managed DATs, unreachable download clients, metadata providers and indexers,
  and database locks or slow queries. Administrators can inspect results, run
  checks on demand and filter health alert types per webhook.

## [0.8.1] - 2026-12-13

### Changed

- Streaming clrmamepro text DAT parser: text files are read block by block
  instead of loading and rescanning the full document. DAT downloads are saved
  to a temporary file and parsed from disk, and manual imports hash and copy
  files without loading them fully into memory.

## [0.8.0] - 2026-12-13

### Added

- **DAT coverage** page showing each managed platform's source, freshness,
  entry count and last check, plus a check for Libretro DAT files that are not
  mapped to a platform yet. DAT update notifications now report how many games
  were added or removed.

## [0.7.0] - 2026-12-13

### Added

- External notification webhooks: generic JSON endpoints, Discord webhooks and
  Telegram bot delivery. Administrators manage them from Settings, choose a
  minimum notification level and enable or disable each endpoint. Deliveries
  are queued in the database, sent by a background worker, retried on transient
  errors and protected by a cross-worker file lock.

## [0.6.0] - 2026-12-13

### Changed

- The singleton `AppSetting` row is cached for the duration of each request
  and background job. This removes repeated settings queries from context
  processors, middleware, 1G1R helpers and views while still invalidating the
  cache immediately when settings are saved.
- Per-platform game counts and the filtered 1G1R/version game IDs are cached
  in a versioned shared cache. The cache is invalidated after catalogue
  changes, scans, DAT syncs, downloads, platform changes and settings saves.
- Adding a platform now queues its first DAT download as a background job
  instead of blocking the HTTP request. The platform is usable immediately and
  the user is notified when its catalogue is ready.
- Editing a platform and changing the global 1G1R settings now queue a
  dedicated catalogue-filter job. The operation reports progress and finishes
  with a notification instead of blocking the request.
- File and unmatched-file listings load the root platform with the rows, and
  filter choices are cached for the duration of the request. The repeated
  count query is also reused from the paginator, cutting the unmatched page
  from 27 to 13 queries in a representative dataset.
- Dashboard polling is slower and the server now returns only the lightweight
  counters when the catalogue revision has not changed, avoiding statistics
  queries and four template renders on every tick. Notification streams also
  refresh every two seconds instead of every second.
- Added database indexes for active background jobs, download queue status
  and ordering, platform catalogue ordering, per-platform game filters,
  unmatched and validation file lookups, CRC matching, recent scans, recent
  history, notifications and enabled indexer ordering.
- SSE snapshots for notifications, platform counts, platform game pages,
  download queue and folder imports now use longer intervals and a short-lived
  shared cache, reducing repeated queries and page rendering across clients.
- DAT verification and import matching now keep only the hash, title and
  variant data they need instead of loading full model objects, and the
  catalogue builder requests only the game columns it uses. This lowers memory
  pressure during scans, imports and DAT synchronisation.
- Added optional PostgreSQL support through `PRESERVARR_DATABASE_URL`, with
  SQLite remaining the default and SQLite-only options applied conditionally.
- Added backend-aware full-text search for games and files. SQLite uses FTS5
  with a contains fallback, while PostgreSQL uses `SearchVector` over a GIN
  index. The index is maintained through model signals and can be rebuilt with
  `manage.py rebuild_search_index`.
- Added CI coverage for SQLite and PostgreSQL. The full suite now runs against
  a real PostgreSQL service, including migrations and full-text search.
- The Docker image now runs Nginx and Gunicorn together. Nginx serves
  `/static/` and `/media/`, proxies Django on an internal port, disables
  buffering for SSE endpoints and stops both processes cleanly on `SIGTERM`.
  WhiteNoise and the Django media-serving route were removed from production.
- Download synchronisation now runs as an in-process background worker started
  with the application, instead of a shell loop that launched a new Django
  process every few seconds. It uses adaptive intervals (10 s while downloads
  are active, 60 s when idle), wakes immediately when a new download is queued,
  and a file lock ensures only one Gunicorn worker polls. Instances without
  download clients return immediately.
- Added query-count regression tests for the Games landing page, Unmatched
  files, dashboard revision handling and notification polling. These guard the
  caching and N+1 fixes as the project evolves.
- Documented SQLite `ANALYZE` and `VACUUM` maintenance for large libraries.
- Audited REST API list serializers for per-row relationship queries and added
  query-count regression tests for games, files, history, download queue and
  scans. Fixed the missing `status_display` serializer method on library scans.
- Cached the alphabetical navigation aggregate per platform, filter, region,
  search and catalogue revision, avoiding a full letter-count query on repeated
  platform page requests.
- Library scans now batch file inserts/updates, owned-game status updates and
  search-index writes instead of issuing several writes per ROM. This reduces
  SQLite lock contention during large scans and imports.
- Further reduced DAT memory pressure: XML DATs are parsed with `iterparse`
  and cleared as they are consumed, parsed entries use slotted dataclasses,
  and folder imports reuse the already-known platform instead of reloading it
  per file. Per-platform matching indexes now hold lightweight game references
  with only the ID, title, variant and status instead of full model objects.

## [0.5.1] - 2026-12-13

### Added

- Platform lists in **Games**, **Platforms** and **Platform catalog** can now
  be sorted by manufacturer (the existing grouping) or alphabetically by name.
  The selected order is preserved across searches, filters and pagination.
- **Files** and **Unmatched files** now have a platform filter, so a single
  platform can be reviewed or cleaned without touching the rest of the library.

### Changed

- Form inputs and selects now share a single CSS base for borders, radius,
  background, typography and focus states. Page-specific rules only adjust
  size or colour, removing duplicated control styles and keeping toolbar
  selects consistent with the rest of the interface.
- The front-end utilities for byte formatting, table cells, bulk-selection
  state and hidden ID fields are now shared through `PreservarrUtils`,
  removing repeated implementations across the release, queue, import,
  games and generic list scripts.
- Platform queries now use shared `managed()` and `ordered()` queryset
  helpers, and background tasks use one helper to mark jobs as running.
  This removes repeated platform-filtering and job-start code across views,
  commands and workers.

### Fixed

- Pagination summaries now show the current page, total pages and entry count
  again instead of blank placeholders.
- Deleting files keeps the active platform filter for the next deletion, and
  clears it automatically only when that platform has no entries left.
- Background job progress no longer mixes processed item IDs with queue
  counters. Automatic searches now count only their missing-game targets, and
  DAT/catalogue jobs update the message and progress bar together so they
  cannot show different positions. The active-task panel also clamps any
  legacy overrun to the job total.

## [0.5.0] - 2026-12-13

### Added

- **Roles and multiuser security**: administrator, editor and viewer roles
  with server-side enforcement; an administrator-only **Users** page; optional
  TOTP two-factor authentication with single-use recovery codes; active
  session listing and revocation; recent sign-in history; and password resets
  by email.
- API keys now support `read`, `write` and `admin` scopes, optional expiry,
  per-key rate limiting and revocation from Settings. Existing keys migrate to
  the `admin` scope so integrations keep working, while new keys default to
  `read`.
- Credentials in settings and download clients are write-only in the REST API
  and are no longer returned by serializers.
- **Read-only mode** in Settings blocks changes from editors and viewers
  during maintenance, and safe security headers are enabled by default.
- Expanded automatic DAT coverage with 69 additional Libretro mappings,
  including Sinclair ZX81, Enterprise 128, DOS, ScummVM, Uzebox, WASM-4,
  PlayStation Minis, Neo Geo MVS, PC-98, PC-FX, FM Towns, Jaguar CD, CD32,
  CDTV and several handheld and console families. The libretro `dat/` tree is
  now used in addition to `metadat/`.
- RomM sync now has its own page with a platform selector, options to create
  games, update metadata or link files, and a **dry run** mode that previews
  the result without changing the database. The page also shows the last sync
  summary.
- Games now store external provider ids imported from RomM: IGDB,
  ScreenScraper, MobyGames, TheGamesDB, LaunchBox, RetroAchievements, Hasheous,
  Steam and Flashpoint. The metadata providers use those ids for an exact
  lookup when available, instead of searching by title.
- RomM versions are stored in a separate `GameRommLink` table, so multiple
  regional/revision siblings can share one catalogue game without overwriting
  each other's RomM id or provider ids.
- RomM sync can now use a configurable **RomM library path** to resolve files
  stored under a different mount point. When the path still does not match, it
  falls back to a local file with the same CRC and then to one with the same
  file name.
- **RomM synchronisation**: the Platforms page now has **Sync from RomM**.
  It imports games for managed platforms, stores their RomM ids, reuses RomM
  metadata and links ROM files that already exist under the matching Preservarr
  library path. Linked games become **Owned**; files are never copied. The sync
  is one-way, checkpointed and keeps RomM-only games during later DAT updates.

### Changed

- Metadata settings are split into **Metadata source**, **Provider
  credentials** and **RomM integration**. RomM remains visible because it is
  also used by the one-way sync; IGDB, TheGamesDB, MobyGames and ScreenScraper
  are only shown when selected as the metadata provider.
- Adding a platform from the catalogue modal now closes the modal and reloads
  the catalogue instead of navigating to the new platform, making it possible
  to add several platforms in a row.
- Settings labels and help texts are fully translatable; remaining English
  strings in the Spanish catalogue were translated.

## [0.4.0] - 2026-12-12

### Added

- Multi-disc and multi-file sets are now detected during import. Every disc is
  imported instead of only the first one, disc/side/part labels are sorted,
  CUE/GDI descriptors are preferred over their BIN tracks, and an `.m3u`
  playlist is generated when two or more discs are present. Imports warn when
  the available discs do not cover all DAT entries.
- **Generic HTML scrapers** are now available as an indexer type. Configure a
  search URL with a `{query}` placeholder and CSS selectors for result rows,
  title, link, size and filename. Preservarr resolves relative URLs, detects
  magnet links and feeds the results into the same manual and automatic search
  flow as the other indexers.
- Long-running background jobs now checkpoint their progress in the database
  and resume after a restart instead of starting over. This covers covers,
  metadata, library scans, DAT updates, indexer searches, platform automatic
  searches, download batches, folder imports and catalogue resets. Interrupted
  jobs keep their processed-item lists and progress, and retry only the
  remaining work.
- Every platform in the catalogue now has artwork. The complete RomM icon set
  is included (ICO images converted to PNG), and platforms without an official
  asset get a generated SVG with their initials and name instead of a bare
  letter.
- **Transmission** is now available as a download client alongside
  qBittorrent. Preservarr talks to its JSON-RPC endpoint, handles the
  session-id handshake and maps Transmission torrents to the same queue,
  selective-file and completed-import flow. Both clients share the path
  mapping, retry and queue features.
- Folder imports can now use **copy**, **move** or **hardlink** mode. Move and
  hardlink preserve the original file instead of recompressing it; hardlink
  verifies that source and library share a filesystem, warns and falls back to
  a copy otherwise. Imports are resumable: processed paths are stored in the
  job, so an interrupted import continues without hashing those files again.
- **IGDB** is now available as a metadata provider. Configure a Twitch
  application's Client ID and Client Secret in **Settings → Metadata**;
  Preservarr caches the app token, maps the platform automatically and imports
  description, developer, publisher, genre and release year. IGDB summaries
  are English-only, so the metadata language only affects other providers.
- **TheGamesDB** is now available as a metadata provider. Configure its free
  API key in **Settings → Metadata**; Preservarr caches the platform, genre,
  developer and publisher tables, matches games by name and platform, and
  imports the overview, companies, genre and release year.
- **MobyGames** is now available as a metadata provider. Configure its API key
  in **Settings → Metadata**; Preservarr caches the platform list, matches
  games by title and platform, and imports the description, genres and release
  year. The games endpoint does not expose companies, so developer and
  publisher are left unchanged. Requests are throttled to the documented
  one-per-second limit.
- The sidebar and dashboard now refresh automatically without reloading the
  page. The **Unmatched files** and **Queue** badges, the dashboard stat cards
  and status breakdown, and the recent-games, recent-activity, last-scan and
  destination-space panels update every few seconds while the tab is visible.

### Changed

- The **Demo metadata** provider is only available when `DEBUG=true`. Outside
  debug mode it is removed from the settings form and an existing demo choice
  falls back to ScreenScraper.

### Fixed

- **1G1R is enforced again** when version grouping is enabled. Games from
  regions outside the configured priority list are excluded from the listing
  and pruned from the stored catalogue; version grouping only chooses the best
  build among the kept regions. Previously the complete-catalogue fallback
  leaked Japan, France, Italy, Brazil, Korea and Australia into catalogues
  whose priority was Spain, Europe, World and USA.

## [0.3.0] - 2026-12-12

### Added

- Automatic ROM search now identifies the console before grabbing a release.
  It reads the torrent path (`No-Intro/Nintendo - …`, TOSEC folders), the
  indexer's console field, or a console tag in the title, and rejects a
  release that confidently belongs to another platform. MiNERVA searches send
  the matching console and a DAT-based maximum size, and read the ROM detail
  page to confirm its console and real size. The expected size uses the median
  DAT entry (not the sum of every region), so a correct regional file is not
  mistaken for a huge pack. Releases with implausible sizes are discarded, and
  if every result is for another console the automatic search reports no
  suitable release instead of downloading the wrong game. Interactive results
  also show the detected console; releases clearly from another platform are
  hidden, while ones whose console is unknown remain visible but sorted after
  the matching-platform results.
- Interactive search now detects torrents already present in the download
  queue, including ones queued for another game. Rows show their real state and
  progress (for example *Downloading · 42 %*), and the action adds the new file
  to the existing torrent instead of creating a duplicate. Selecting the same
  file again shows it as already queued.
- Library scans are now incremental: files that are already indexed and keep
  the same size are not read or verified again, so a scan only processes new
  ROMs. A file whose size changed is verified again, and files left unlinked by
  an interrupted import are re-matched by title without hashing. A new **Full
  scan** action in the platform's more-actions menu (and `scan_library --full`)
  re-verifies every file and refreshes its CRC, for example after changing the
  platform DAT. Catalogue resets always use a full scan.
- ZX Spectrum now downloads the full TOSEC catalogue instead of the
  No-Intro "+3" disk subset, which only contained about 130 games. TOSEC
  format markers (`+3`, `16K`, `48K`, `128K`, `Side A`, `Disk 1`, `[a]`,
  `[h …]`…) are grouped as one game per title, so a library dump in any
  format still matches the catalogue entry.
- Game versions are grouped like RomM by default: one catalogue entry per
  game with a clean title, choosing the best build. A final release wins over
  a revision, a revision over a prototype and a prototype over a hacked or
  translated dump; the highest `Rev`/`Proto`/`v` number wins (`v1.10` over
  `v1.9`, `Rev 3` over `Rev 1`, `Proto 3` over `Proto 1`); and clean or
  verified dumps win over `[a]`, `[t]`, `[h …]`, `[tr …]` or `[b]` variants.
  Disable **Group game versions** on a platform to restore the complete
  library with every hack, translation and prototype as its own game.
- In-process scheduler for periodic maintenance. DAT updates and library scans
  now run every 24 hours by default, staggered, without needing Celery, Redis
  or the old shell loops in the container entrypoint. They are queued on the
  normal background worker, so they show progress and notifications, and their
  enabled state and interval can be changed from **Settings → Scheduled
  tasks**.
- Arcade platforms now download the consolidated MAME catalogue from the
  libretro mirror automatically, including the hashes needed to verify ROM
  sets. Amstrad CPC and GX4000 use their current TOSEC catalogues.
- Platform pages now accept a manually uploaded DAT file (and an optional
  clone list) to build the catalogue for platforms without an automatic
  source, such as Amstrad PCW. The edit form links to the import section,
  and adding a platform now opens its page so the form is immediately
  visible.
- Unmatched files can now be marked as ignored from the list, without
  deleting them. Ignored files are hidden by default and can be reviewed or
  restored from the **Show ignored** view.
- Platforms can now use a separate import format for optical disc images
  (for example ZIP for normal ROMs and CHD for discs). CHD imports can chain
  up to four `chdman` compression codecs in a custom order (zlib, zstd, lzma,
  huff, flac and the CD variants cdzl, cdzs, cdlz, cdfl), or use chdman's
  automatic choice instead of the numeric compression level. ROMs and disc
  images have separate compression levels, and their controls appear directly
  below the corresponding format selector. The codecs use the same
  drag-and-drop ordered list as 1G1R: the CHD list replaces the level when
  CHD is selected, and the level comes back for ZIP, 7z, CSO and ZSO.

### Fixed

- The **BIOS required** checkbox in the platform form always starts a new
  row, keeping the right-hand slot empty when no disc compression control is
  shown.
- Spanish game counts now use the plural form (“3051 juegos” instead of
  “3051 juego”) in the platform and dashboard listings. Other manually
  pluralised messages, such as platform monitoring and queue counts, are now
  translated with `ngettext` as well.
- The Amstrad CPC DAT URL pointed to a non-existent No-Intro path (HTTP 404).
  It now uses the current TOSEC catalogue published by libretro.
- Library scans no longer download cover art while indexing. Covers are
  queued as a separate job once the scan has finished, so the scan is marked
  as complete and the background queue can continue instead of appearing
  stuck until it is cancelled manually.
- A scan left "running" by an interrupted process is now closed when the
  folder is scanned again, instead of staying active forever in the UI.
- Adding a platform whose DAT download fails (for example Amstrad CPC or
  Arcade) no longer crashes with a `ValueError` from an unsaved `DatFile`.
  The platform is added and the catalogue filters are applied without a DAT.

## [0.2.2] - 2026-12-11

### Added

- A **Reset catalogue** action that deletes the managed game catalogue,
  re-downloads the DATs and rescans the library in a background task.

### Changed

- The DAT is now the source of truth: games whose title is no longer present
  in the DAT are removed from the database. Their files become unmatched and
  can be relinked by a later scan.
- ROM → DAT entry → catalogue game matching and the catalogue filter check
  now live in one shared module used by scans, folder imports and downloads.
- qBittorrent downloads no longer pause or resume torrents repeatedly. A new
  torrent is added with the `MetadataReceived` stop condition, so qBittorrent
  pauses it by itself once the metadata is available; only the requested file
  is enabled afterwards. A torrent that already exists only gets its requested
  file at priority 1, and its other files are left untouched.

### Fixed

- The importer now matches DAT entries to the exact catalogue game and checks
  the active 1G1R and version filters before copying a file. Entries excluded
  by the filters are reported as unmatched instead of being imported and
  rejected by the next scan.
- Completed torrents are only imported when qBittorrent reports the download
  as verified and complete, preventing corrupted ZIPs from partially
  downloaded files.

## [0.2.1] - 2026-12-10

### Added

- Bulk selection and deletion on the Files and Unmatched files pages, using
  the same selection bar and confirmation modal as the game catalogue.
- Delete-from-disk and record-only actions on the Files page, matching the
  Unmatched files page.

### Changed

- Single-entry delete actions in list views now open a confirmation modal,
  keeping the full confirmation page as a no-JavaScript fallback.
- Updated GitHub Actions to Node.js 24-compatible releases: `actions/checkout@v7`,
  `docker/setup-buildx-action@v4`, `docker/login-action@v4`,
  `docker/metadata-action@v6` and `docker/build-push-action@v7`.

## [0.2.0] - 2026-12-10

### Added

- Unmatched files page listing indexed ROMs that could not be linked to a
  catalogue game, with actions to remove only the record or delete the file
  from disk.
- Per-platform **Group game versions** option for prototypes, betas, demos,
  revisions and alternate builds (`Proto 1`, `Rev 1`, etc.).
- Keep-me-signed-in option on the login page.
- Automatic DAT download when a platform is added from the platform catalogue.
- Background DAT update task with progress and completion notifications.
- Platform editor and add-platform modal with the complete platform form.
- Floating tooltips that are not clipped by scrollable tables.
- Spanish translations for the new pages, platform options and messages.

### Changed

- The platform game listing now applies 1G1R and version grouping before
  displaying games, so excluded regions and duplicate builds are hidden even
  when their files are kept on disk.
- 1G1R once again excludes regions outside the configured priority list and
  selects one release per regional group.
- Scans only fetch covers for newly indexed files and can be cancelled.
- Platform catalogue header actions use compact icon buttons and a More
  actions menu.
- Page header actions now share the same alignment, spacing and responsive
  layout.
- Docker Hub installation instructions and published image documentation.

### Fixed

- Jobs no longer remain stuck in the running state after their runner returns.
- Scanned files are matched to their exact DAT release instead of a normalised
  title shared by several editions.
- Games left as owned without files are reset to missing.
- `chdman` calls now time out instead of hanging a scan or import.
- The platform form modal scrolls correctly and locks the background page.
- The platform form modal initialiser no longer depends on the folder picker.
- Corrected fuzzy Spanish translations that were falling back to English.
- Corrected the Docker run example to persist `/data` and document the
  required host and CSRF settings.

## [0.1.0] - 2026-12-10

First public release.

### Added

- RomM-compatible platform catalogue with 454 predefined platforms.
- DAT-driven game catalogue with 1G1R region priority.
- Library scanner with CRC32 verification for regular files, ZIP, 7z, CSO, ZSO
  and CHD images.
- DAT downloading, caching and Retool clone-list support.
- Cover art lookup from Libretro thumbnails, stored locally as WebP.
- Metadata providers: ScreenScraper, RomM and offline demo metadata.
- Selective monitoring and automatic or interactive release search.
- Internet Archive direct downloads, MiNERVA torrents and Prowlarr import.
- qBittorrent download client with queue synchronisation and retries.
- Mixed-folder importer that identifies ROMs by CRC.
- File renaming preview and verified rename actions.
- Background job queue with progress, notifications and cancellation.
- Activity history, dashboard and versioned REST API.
- Login, user profiles, Spanish interface and per-user language preference.
- Docker and Docker Compose deployment, including the development compose
  setup with qBittorrent.
- GitHub Actions workflow that publishes Docker Hub images on tag pushes.
- MIT licence.
