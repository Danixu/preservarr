# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Features

- [ ] Add webhooks and external notifications (Discord, Telegram, etc.).
- [ ] Add a remote catalogue to calculate missing games per platform.

## Performance and reliability

### Server and database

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

### PostgreSQL support

- [ ] Add a PostgreSQL CI job that runs migrations, the full test suite and
  the full-text search tests.
- [ ] Review raw SQL, case-insensitive ordering, JSON queries and migrations
  for cross-backend compatibility under PostgreSQL.

### Additional opportunities

- [ ] Audit REST API serializers and viewsets for N+1 queries, especially
  related games, platforms, files and history resources.
- [ ] Review the alphabetical platform navigation aggregate for very large
  catalogues and cache it if needed.
- [ ] Add SQLite maintenance guidance: `ANALYZE`, database-size checks and
  occasional `VACUUM`.
- [ ] Review background jobs that call external services and cap how many can
  run concurrently, so slow providers do not occupy all workers.

## Technical status

- Test suite: 503 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
