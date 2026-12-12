# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Immediate

- [ ] Decide whether the live sidebar/dashboard updates ship as `0.3.1` or
      wait for the next planned release.
- [ ] Publish the pending live-update work after review.

## Features

- [ ] Add generic HTML scrapers.
- [ ] Add advanced set detection for complete sets and multi-disc games.
- [ ] Add webhooks and external notifications (Discord, Telegram, etc.).
- [ ] Add roles and permissions (administrator, guest) and per-user API keys.
- [ ] Add a remote catalogue to calculate missing games per platform.
- [ ] Add synchronisation with an existing RomM instance.

## Improvements

- [ ] Add more download clients besides qBittorrent.

## Known limitations

- qBittorrent is the only download client.
- The job queue runs in-process and recovers interrupted jobs after a restart.

## Technical status

- Test suite: 394 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
