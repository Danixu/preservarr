# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Immediate

- [ ] Decide whether the live sidebar/dashboard updates ship as `0.3.1` or
      wait for the next planned release.
- [ ] Publish the pending live-update work after review.

## Features

- [ ] Add more metadata providers: IGDB, TheGamesDB and MobyGames.
- [ ] Add Newznab support and generic HTML scrapers.
- [ ] Support automatic imports with hardlinks and advanced set detection.
- [ ] Replace the in-process queue with a persistent task queue
      (Celery + Redis).
- [ ] Add webhooks and external notifications (Discord, Telegram, etc.).
- [ ] Add roles and permissions (administrator, guest) and per-user API keys.
- [ ] Add a remote catalogue to calculate missing games per platform.
- [ ] Add synchronisation with an existing RomM instance.

## Improvements

- [ ] Add live counters for the download queue and other sidebar sections.
- [ ] Update the remaining dashboard panels live: recently added games,
      recent activity, last scan and destination free space.
- [ ] Add more download clients besides qBittorrent.

## Known limitations

- qBittorrent is the only download client.
- Automatic search supports Archive.org, MiNERVA, Prowlarr, Torznab and RSS;
  there is no native Newznab integration.
- The sidebar only updates the **Unmatched files** counter live.
- The dashboard updates its stat cards and library-status breakdown live, but
  not the recent lists, last scan or free-space values.
- The job queue runs in-process and recovers interrupted jobs after a restart,
  but it is not a fully persistent queue such as Celery.

## Technical status

- Test suite: 394 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
