# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

> Context: personal/self-hosted use. Prioritize pragmatic improvements; avoid
> enterprise-only requirements (e.g. mandatory 2FA/SSO).

## Technical status

- Test suite: 708 tests passing (`python manage.py test`).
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
- [ ] **Store a bounded, time-limited import history**: keep a per-import
  audit history for a configurable retention period (for example
  `PRESERVARR_IMPORT_HISTORY_DAYS`, default 90 days) listing every file that
  was actually processed and the action taken (`imported`, `skipped`,
  `failed`, moved/renamed, etc.), including source path, destination, game,
  platform and message. Do not store per-file entries for ignored files
  (`unmatched`, `duplicate`, and preview-only `ready` entries); keep only
  aggregate counters for those so large folder imports do not bloat the
  database or UI. Purge expired history with the scheduler/cleanup command and
  keep the UI history table/filter working against the stored records.
- [x] **Reuse DAT and catalogue indexes across an import batch instead of
  loading every entry per file**: `import_source()` now accepts an
  `ImportCache` shared by `import_folder()`, which builds `_dat_lookup`,
  `build_game_index` and `DatVerifier` once per platform per batch (the
  verifier reuses the `by_crc` map from the same DAT load). `_match_entry()`
  reuses the CRC already computed during verification instead of reading the
  payload again. Added a regression test asserting indexes are built once per
  platform even when several files are imported from the same batch.
- [ ] **Extract only the needed payload and avoid a full temp round-trip**:
  folder import pre-checks archives from metadata, but once matched
  `import_source()` extracts all allowed members to `DATA_DIR/preservarr-import-*`
  and then repacks them. Read/inspect the target member directly, extract only
  the member being imported (or stream it from the archive), and clean up only
  on failure paths that actually create temporary files. Pass the already
  resolved DAT entry/lookup context from `import_folder()` instead of repeating
  the lookup inside `import_source()`.
- [ ] **Compress in blocks and streaming**: redesign import packing so source
  archives/members and disc images are read and written in bounded chunks
  through the compressor (ZIP/7z deflate/LZMA2, CSO/ZSO block stream and CHD
  tooling), without holding a whole ROM/ISO or extracted tree in memory or
  staging a complete uncompressed copy. If the source is already in the
  platform's destination format and keeps the same name, copy/move it without
  decompressing and recompressing it (including CSO/ZSO and CHD where possible).
- [ ] **Avoid rescanning the whole platform after every download import**:
  `import_source(scan=True)` and download sync currently run `scan_root()` over
  the entire platform after each imported file. Queue one scan per platform
  after a batch, or index just the written file(s), so a batch of downloads does
  not walk and re-query the whole library repeatedly.
- [ ] **Remove the external 7-Zip CLI helper and use `py7zr` only**: delete
  `apps/library/sevenzip.py`, its use in `_extract_7z()`, the `7zip` package from
  the Docker image, and its tests/docs. Do not try to support every 7z filter
  through an external binary: if `py7zr` cannot extract an archive's compression
  method, fail with a clear error telling the user to extract that archive
  manually before importing it.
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