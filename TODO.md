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

- [ ] Make the database backend configurable while keeping SQLite as the
  default. Add `PRESERVARR_DATABASE_URL` (or equivalent `DJANGO_DB_*`
  variables) and a documented Docker Compose example.
- [ ] Apply the SQLite-only options (`PRAGMA`, `transaction_mode`,
  `busy_timeout`) conditionally when the engine is SQLite.
- [ ] Add the PostgreSQL driver (`psycopg`) to the dependencies.
- [ ] Make SQLite-specific concurrency tests conditional or cover both
  backends.
- [ ] Add a PostgreSQL CI job that runs migrations and the full test suite.
- [ ] Review raw SQL, case-insensitive ordering, JSON queries and migrations
  for cross-backend compatibility.
- [ ] Document migrating an existing installation from SQLite to PostgreSQL.
- [ ] Implement full-text search through a backend-specific abstraction:
  SQLite FTS5 on SQLite and `tsvector`/GIN or `pg_trgm` on PostgreSQL. FTS5 is
  SQLite-only; it should not leak into model/view code.

### Additional opportunities

- [ ] Evaluate the full-text search abstraction above for game and file
  searches. The current `icontains` searches cannot use normal B-tree indexes.
- [ ] Audit REST API serializers and viewsets for N+1 queries, especially
  related games, platforms, files and history resources.
- [ ] Review the alphabetical platform navigation aggregate for very large
  catalogues and cache it if needed.
- [ ] Add SQLite maintenance guidance: `ANALYZE`, database-size checks and
  occasional `VACUUM`.
- [ ] Review background jobs that call external services and cap how many can
  run concurrently, so slow providers do not occupy all workers.

## Technical status

- Test suite: 500 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
