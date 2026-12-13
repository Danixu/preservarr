# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Features

- [ ] Add webhooks and external notifications (Discord, Telegram, etc.).
- [ ] Add a remote catalogue to calculate missing games per platform.

## Performance and reliability

### Server and database

- [ ] Finish streaming the remaining full-memory paths: the clrmamepro text
  parser and folder import candidate discovery. The latter currently builds a
  sorted list of every matching path before importing; streaming it would keep
  memory flat on huge import folders.
- [ ] Serve `/media/` through WhiteNoise, Nginx or the reverse proxy instead of
  `django.views.static.serve`.
- [ ] Replace the `sync_downloads` shell loop that starts a new Django process
  every 5 seconds with a persistent worker or a less aggressive interval.
- [ ] Reduce SQLite write contention from scans/imports by batching writes and
  reviewing transaction boundaries; consider PostgreSQL for real multiuser
  deployments.
- [ ] Add performance regression tests or query-count assertions for the
  Games landing page, Unmatched files, dashboard and notification snapshots.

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
