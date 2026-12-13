# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Features

- [ ] Add webhooks and external notifications (Discord, Telegram, etc.).
- [ ] Add a remote catalogue to calculate missing games per platform.

## Performance and reliability

### User experience

- [ ] Cache the per-platform game counts and filtered game IDs used by the
  Games landing page. Invalidate them after scans, DAT syncs, 1G1R changes and
  settings changes.
- [ ] Introduce a cached catalogue key per platform for 1G1R and version
  grouping, so opening a platform does not recompute everything on every
  request and filter change.
- [ ] Move the initial DAT download and catalogue build when adding a platform
  to a background job instead of blocking the HTTP request.
- [ ] Move `reapply_one_game_one_rom()` when editing a platform and
  `reapply_all_one_game_one_rom()` when changing Settings to background jobs
  with progress and notifications.
- [ ] Add `root__platform` to the `select_related` of the file listings to
  remove the N+1 query on Unmatched files.
- [ ] Cache filter choices inside `SearchListView` during a request and avoid
  recalculating the same `get_queryset().count()`.
- [ ] Reduce dashboard and notification refresh work: longer intervals,
  change detection and avoiding full panel renders when nothing changed.

### Server and database

- [ ] Cache `AppSetting.get_solo()` in memory/cache and invalidate it on save.
  It is queried repeatedly by context processors, middleware, 1G1R and
  read-only checks.
- [ ] Add database indexes for:
  - `BackgroundJob(status, created_at)`.
  - `DownloadItem(status)`.
  - `GameFile(game, ignored)` and `GameFile(root, crc32)`.
  - `Game(platform, sort_title)` and `Game(platform, status)`.
- [ ] Tune the SSE endpoints:
  - Increase snapshot intervals where 1 s is unnecessary.
  - Stop recalculating `platforms_game_counts()` for up to 100 platforms on
    every platform-index tick.
  - Avoid full queue pagination and notification queries on every tick when
    nothing has changed.
- [ ] Process DATs, DAT entries and game indexes in batches/iterators instead
  of loading the full catalogue into memory. Focus on `parse_dat`,
  `sync_games_from_dat`, `DatVerifier`, `build_game_index` and folder import.
- [ ] Serve `/media/` through WhiteNoise, Nginx or the reverse proxy instead of
  `django.views.static.serve`.
- [ ] Replace the `sync_downloads` shell loop that starts a new Django process
  every 5 seconds with a persistent worker or a less aggressive interval.
- [ ] Reduce SQLite write contention from scans/imports by batching writes and
  reviewing transaction boundaries; consider PostgreSQL for real multiuser
  deployments.
- [ ] Add performance regression tests or query-count assertions for the
  Games landing page, Unmatched files, dashboard and notification snapshots.

## Technical status

- Test suite: 491 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
