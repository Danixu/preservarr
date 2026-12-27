# Preservarr

[![Docker Pulls](https://img.shields.io/docker/pulls/danixu86/preservarr)](https://hub.docker.com/r/danixu86/preservarr)

**Preservarr** is a ROM manager and game library built with the same philosophy as the *arr* family (Sonarr, Radarr, Lidarr): a self-hosted web application that centralises your catalogue, sources, downloads and collection status.

> It includes a DAT-driven catalogue, a library scanner and verifier, direct downloads from the Internet Archive, qBittorrent, Transmission and Deluge integration, a REST API and Docker deployment.

See [CHANGELOG.md](CHANGELOG.md) for the version history.

---

## Features

- **Platform browsing**: the *Games* section shows a grid of consoles with the progress of each collection and its artwork.
- **Per-platform catalogue** with **All / Owned / Missing / Downloading** filters and search within the platform.
- **Predefined RomM-compatible catalogue**: all 454 platforms supported by RomM are available with their official name, slug and folder. Only the platforms you choose are managed, and custom platforms cannot be created.
- **Platform artwork**: every catalogue platform has an icon, using the RomM asset set where available and a generated SVG with the platform initials otherwise.
- **Game catalogue from DAT files**: each platform shows all of its games, marking those not present on disk as *Missing*, with a table view by default and a Posters/Table toggle that remembers your choice across platforms.
- **1G1R as a hard filter**: only one variant per game is stored according to the region priority (global or per platform); changing it recalculates the catalogue automatically.
- **Selective monitoring**: when adding a platform, you choose whether to monitor all of its games and whether to use them as search targets. In the table view you can enable or disable each game with an icon next to its name. Monitored games that are missing are shown as **Monitored**.
- **Automatic search**: per game or per platform, it searches the indexers and picks the best release by title, region, console/path and size. Releases that confidently name another console, or whose size does not fit the DAT, are discarded before choosing. Owned games missing a disc/side of a multi-part set remain searchable and only missing parts are queued. Interactive search remains available for manual selection.
- **Automatic local cover art**: covers are downloaded to `data/media/covers/` and converted to WebP when a game is added, when the library is scanned or through **Update covers**. Broken images are validated and covers can be forced from the game page.
- **Metadata from ScreenScraper, IGDB, TheGamesDB, MobyGames or RomM**: description, developer, publisher, genre and year. Changing the language or provider refreshes the catalogue automatically.
- **RomM synchronisation** (one-way): import the games of managed platforms from RomM, reuse their metadata, and link ROM files that already exist under the matching Preservarr library path. It marks linked games as owned, keeps RomM ids and never copies files.
- **Task queue, notifications and scheduler**: cover updates are processed one platform at a time, with a progress bar in the notification bell and a message when finished. Long jobs checkpoint their progress in the database, so an interrupted process resumes near the point where it stopped. A built-in scheduler queues DAT updates and library scans every 24 hours by default, staggered and configurable from *Settings*, without Celery or Redis.
- **Local DAT catalogues**: CRC/MD5/SHA1 per platform, parent/clone groups, supplemental digital/update/DLC/music/video catalogues and an optional daily update for managed platforms only.
- **Configurable platforms** (NES, SNES, Mega Drive, PS1, GBA, NDS and more), with ROM extensions and BIOS requirements.
- **Configurable destination folder** in *Settings*: each managed platform automatically uses its official RomM subfolder.
- **Per-platform import format**: choose one format for regular ROMs and another for optical disc images (ZIP, 7z, CSO, ZSO or CHD), with a compression level, a CHD codec and DAT-based renaming.
- **File scanner** (`scan_library`) and a per-platform **Refresh** button: indexes ROMs, calculates CRC32, adds new files and removes records for files that are no longer on disk. Scans are incremental and only read new or changed files; a separate **Full scan** action re-verifies the whole platform. It runs automatically every day.
- **Folder import workflow**: preview a mixed folder before importing, skip files whose CRC already exists, choose configurable naming rules and platform priority, and optionally watch a folder so new files are imported automatically.
- **Direct downloads** from the Internet Archive, managed by the application itself: files are saved into the platform folder and indexed automatically.
- **MiNERVA** for torrents and **Prowlarr** to import and reuse your existing indexers/scrapers.
- **qBittorrent, Transmission or Deluge** as the download client, with a connection test from its settings.
- **Saved views** for list pages, extra history filters, selectable metric history periods, bulk ignore/missing actions and per-user notification preferences for health and API events.
- **Activity history** and a dashboard with statistics. The sidebar counters (unmatched files and active queue items) and the dashboard stat cards, status breakdown, recent games, recent activity, last scan and destination free space refresh automatically without reloading the page.
- **Administrator metrics** page with library status, download queue, background jobs, DAT coverage, webhook deliveries, users, storage roots, largest platforms and recent errors, plus daily historical snapshots and an optional Prometheus exporter.
- **Server logs** viewer for administrators, with level and text filters and rotated log files. Logs are written to `data/logs/preservarr.log` and rotated automatically.
- **Full-instance backups** for administrators: native SQLite or PostgreSQL dump, covers, DAT files and clone lists in one archive, with scheduled runs, retention, download and a validated restore flow that creates a safety copy first.
- **Health checks and alerts** for disk space, repeated job failures, stale DATs, download clients, metadata providers, indexers and database locks or slow queries. Administrators can review the latest state, run checks and choose which alert types each webhook receives.
- **Library integrity** scans with resumable checkpoints, DAT-based verification, duplicate and missing-file detection, and optional quarantine of problem files.
- **Mandatory authentication** across the entire web interface (login/logout), with optional TOTP or WebAuthn passkeys, configurable password rules, login/2FA throttling and an optional administrator 2FA requirement.
- **Versioned REST API** (`/api/v1/`) protected with API keys.
- **Django admin** at `/admin/` for advanced management.
- Dark interface inspired by the *arr* applications.
- Docker and Docker Compose ready to use, with prebuilt images on Docker Hub.

## Stack

| Component | Version |
|---|---|
| Python | 3.11+ (tested with 3.14) |
| Django | 5.2 |
| Django REST Framework | 3.15+ |
| Database | SQLite (default) |
| Web server | Nginx + Gunicorn |

## Project structure

```
preservarr/
├── apps/
│   ├── api/              # REST API (serializers, viewsets, router)
│   ├── core/             # Instance settings, API keys, dashboard, health
│   ├── downloadclients/  # Download clients and queue
│   ├── games/            # Games and metadata
│   ├── history/          # Activity audit
│   ├── indexers/         # ROM sources
│   ├── library/          # Destinations, files and scanner
│   ├── platforms/        # Consoles and systems
├── preservarr/           # Django project configuration
├── templates/            # Templates (base, dashboard, CRUD, details)
├── static/               # CSS, JS and favicon
├── data/                 # SQLite, library and local covers (git-ignored)
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── manage.py
└── requirements.txt
```

## Quick start

### 1. Local environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Local development: enables DEBUG and the development settings.
cp .env.example .env

python manage.py migrate
python manage.py seed_demo          # sample data (optional)
python manage.py runserver 0.0.0.0:8787
```

Open <http://localhost:8787>. The interface redirects to `/login/` and requires an authenticated user.

Migrations automatically create an initial administrator:

```text
username: admin
password: preservarr
```

Change it in production with `PRESERVARR_ADMIN_USERNAME`, `PRESERVARR_ADMIN_PASSWORD` and `PRESERVARR_ADMIN_EMAIL`, or later from `/admin/`. If you prefer another user, run `python manage.py createsuperuser`.

You can also use the Makefile:

```bash
make install
make migrate
make seed
make run
```

### 2. Docker

```bash
cp .env.example .env
# Edit DJANGO_SECRET_KEY before exposing the instance
docker compose up -d --build
```

The container applies migrations on startup and stores the database and library in `./data`.
The image runs as an unprivileged user (UID/GID `1000` by default). If your
host user has different IDs, set `PRESERVARR_UID` and `PRESERVARR_GID` in
`.env`, and make sure `./data` is writable by that user:

```bash
mkdir -p data
sudo chown -R "$(id -u):$(id -g)" data
```

The container also drops all Linux capabilities and sets
`no-new-privileges`, uses `umask 027`, and keeps the top-level data directory
at mode `750`. Existing files keep their current permissions; you can tighten
them manually with `chmod -R o-rwx data` if needed.

Nginx runs inside the container on port **8787** and proxies Django/Gunicorn on
an internal port. It serves `/static/` from `/app/staticfiles/` and `/media/`
from `/data/media/`, so cover art and static assets do not consume Gunicorn
workers. Both Nginx and Gunicorn run as an unprivileged user and are stopped
gracefully when the container receives `SIGTERM`.

### 3. Published Docker image

Every tag pushes a production image to Docker Hub at
[`danixu86/preservarr`](https://hub.docker.com/r/danixu86/preservarr):

```bash
docker pull danixu86/preservarr:latest
```

Each release is also available under its version tag:

```bash
docker pull danixu86/preservarr:v0.2.2
```

The image listens on port **8787**. Its working directory is `/app`, so by
default the state is written to `/app/data`; mounting a volume at `/data`
without also setting `PRESERVARR_DATA_DIR=/data` would not persist anything.
A minimal run:

```bash
docker run -d \
  --name preservarr \
  --restart unless-stopped \
  --user "$(id -u):$(id -g)" \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  -p 8787:8787 \
  -v "$PWD/data:/data" \
  -e PRESERVARR_DATA_DIR=/data \
  -e DJANGO_SECRET_KEY=change-me-to-a-long-random-string \
  -e DJANGO_DEBUG=false \
  -e DJANGO_ALLOWED_HOSTS=preservarr.example.com \
  -e DJANGO_CSRF_TRUSTED_ORIGINS=https://preservarr.example.com \
  danixu86/preservarr:latest
```

`DJANGO_ALLOWED_HOSTS` must contain every hostname or IP used to reach the
instance (comma-separated). `DJANGO_CSRF_TRUSTED_ORIGINS` must contain the full
origin, including the scheme, when the instance is served over HTTPS or behind
a reverse proxy. For local access only, use
`DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1` and omit the CSRF variable.

To use the published image with Compose, replace `build: .` in
`docker-compose.yml` with the image reference:

```yaml
services:
  preservarr:
    image: danixu86/preservarr:latest
```

The first run creates the initial administrator (`admin` / `preservarr`); change
it with the `PRESERVARR_ADMIN_*` variables or from `/admin/`.

### Docker development

To develop without rebuilding the image on every change:

```bash
make docker-dev
# equivalent to:
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

The development overlay uses the Compose `ports: !override` syntax, so it
requires **Docker Compose v2.24 or newer**. On older versions, edit
`docker-compose.dev.yml` to remove the base `ports` entry or use a separate
dev compose file instead.

The development compose file:

- mounts the entire project at `/app`;
- runs `runserver` with autoreload;
- enables `DJANGO_DEBUG`;
- disables the daily DAT and library scan loops.

Changes to Python, templates, CSS and JS are picked up on save. Data remains
in `./data`. The development server listens on **<http://localhost:8788>**
by default to avoid clashing with a production instance or an old `runserver`
on port 8787. You can change the published host port with
`PRESERVARR_DEV_PORT` (the container's internal port remains 8787). If you
change `requirements.txt` or the `Dockerfile`, run the command again with
`--build`.

If you see strange errors about tables or code that no longer exists, check
that you are opening port 8788 and not an old process on port 8787:
`ss -ltnp | grep -E '8787|8788'`.

The development compose file also includes **qBittorrent**:

- Web UI: <http://localhost:8080> (configurable with `QBITTORRENT_WEBUI_PORT`).
- In Preservarr, configure the client with host `qbittorrent` and port `8080`.
- The temporary password for `admin` appears in the logs:
  `docker compose -f docker-compose.yml -f docker-compose.dev.yml logs qbittorrent`.
- Its downloads go to `/downloads`, mounted at `./data/downloads`, separate
  from the library. When you want to import something, move or copy it to the
  platform folder inside `./data/library` and run a scan.

## Configuration

Configuration is read from environment variables (see `.env.example`):

| Variable | Default | Description |
|---|---|---|
| `DJANGO_SECRET_KEY` | insecure development key | Required outside DEBUG; startup fails while it is a placeholder |
| `DJANGO_DEBUG` | `false` | Set to `true` only for local development |
| `DJANGO_ALLOWED_HOSTS` | `*` only when DEBUG | Allowed hosts, comma-separated |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | empty | Trusted origins for CSRF |
| `PRESERVARR_UID` | `1000` | Host UID used to run the Docker container |
| `PRESERVARR_GID` | `1000` | Host GID used to run the Docker container |
| `PRESERVARR_DATA_DIR` | `./data` | Database and library |
| `PRESERVARR_DATABASE_URL` | empty | Optional PostgreSQL URL, e.g. `postgresql://user:pass@host:5432/preservarr` |
| `PRESERVARR_NGINX` | `true` | Start the bundled Nginx server in the container |
| `PRESERVARR_DB_CONN_MAX_AGE` | `60` | PostgreSQL persistent connection age in seconds |
| `PRESERVARR_DB_PATH` | `$DATA_DIR/db.sqlite3` | Alternative SQLite path |
| `PRESERVARR_SQLITE_TIMEOUT` | `30` | Seconds to wait before returning `database is locked` |
| `PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT` | `1000` | WAL pages between automatic checkpoints (~4 MiB) |
| `PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB` | `64` | Maximum WAL file size kept after a checkpoint, in MiB |
| `PRESERVARR_SQLITE_ANALYZE` | `true` | Enable the weekly SQLite `ANALYZE` task |
| `PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS` | `168` | Hours between SQLite `ANALYZE` runs (deferred while jobs are active) |
| `PRESERVARR_INDEXER_TIMEOUT` | `20` | Timeout for indexer searches and connections |
| `PRESERVARR_QBITTORRENT_TIMEOUT` | `20` | Timeout for download client API calls |
| `PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES` | `134217728` | Maximum size for qBittorrent API responses (torrent/file listings; 128 MiB) |
| `PRESERVARR_QBITTORRENT_CACHE_SECONDS` | `10` | Seconds the torrent listing is reused before being queried again |
| `PRESERVARR_QBITTORRENT_METADATA_TIMEOUT` | `120` | Maximum time a batch waits for magnet metadata |
| `PRESERVARR_DOWNLOAD_TIMEOUT` | `1800` | Maximum timeout for a direct download |
| `PRESERVARR_DOWNLOAD_SYNC` | `true` | Synchronise the download client queue in Docker |
| `PRESERVARR_DOWNLOAD_SYNC_ACTIVE_INTERVAL` | `10` | Poll interval while downloads are active |
| `PRESERVARR_DOWNLOAD_SYNC_IDLE_INTERVAL` | `60` | Poll interval when the queue is idle |
| `PRESERVARR_WEBHOOK_TIMEOUT` | `10` | Timeout for external notification webhooks |
| `PRESERVARR_WEBHOOK_INTERVAL` | `5` | Seconds between webhook delivery queue checks |
| `PRESERVARR_LIBRARY_PATH` | empty | Overrides the library folder (useful in Docker) |
| `PRESERVARR_IMPORT_PATH` | `/data/import` | Default folder for the global importer (`DATA_DIR/import`) |
| `PRESERVARR_BACKUP_DIR` | `$DATA_DIR/backups` | Folder for backup archives |
| `PRESERVARR_BACKUP_SCHEDULE` | `true` | Enable the scheduled backup task |
| `PRESERVARR_BACKUP_INTERVAL_HOURS` | `24` | Hours between scheduled backups |
| `PRESERVARR_BACKUP_RETENTION` | `7` | Automatic backups kept before pruning |
| `PRESERVARR_BACKUP_TIMEOUT` | `3600` | Maximum seconds for a PostgreSQL dump or restore |
| `PRESERVARR_BACKUP_INCLUDE_MEDIA` | `true` | Include cover art in backups |
| `PRESERVARR_BACKUP_INCLUDE_DATS` | `true` | Include DAT files and clone lists in backups |
| `PRESERVARR_HEALTH_ENABLED` | `true` | Enable system health checks |
| `PRESERVARR_HEALTH_SCHEDULE` | `true` | Enable the scheduled health check task |
| `PRESERVARR_HEALTH_INTERVAL_HOURS` | `1` | Hours between scheduled health checks |
| `PRESERVARR_HEALTH_REPEAT_HOURS` | `24` | Repeat an unchanged alert after this many hours |
| `PRESERVARR_HEALTH_DISK_PERCENT` | `10` | Warn when a storage location has less free space than this percentage |
| `PRESERVARR_HEALTH_DISK_GB` | `5` | Warn when a storage location has less free space than this many GiB |
| `PRESERVARR_HEALTH_JOB_FAILURES` | `3` | Failed background jobs that trigger an alert |
| `PRESERVARR_HEALTH_JOB_WINDOW_HOURS` | `24` | Window used to count failed background jobs |
| `PRESERVARR_HEALTH_DAT_STALE_DAYS` | `14` | Days before a managed DAT counts as stale |
| `PRESERVARR_HEALTH_TIMEOUT` | `10` | Timeout in seconds for health connectivity checks |
| `PRESERVARR_HEALTH_DB_SLOW_MS` | `2000` | Slow database query threshold in milliseconds |
| `PRESERVARR_HEALTH_DB_LOCK_WINDOW_HOURS` | `24` | Window for scanning logs for database lock messages |
| `PRESERVARR_METRICS_SNAPSHOT` | `true` | Enable the daily metric snapshot task |
| `PRESERVARR_METRICS_INTERVAL_HOURS` | `24` | Hours between metric snapshots |
| `PRESERVARR_METRICS_RETENTION_DAYS` | `730` | Days of metric snapshots to keep |
| `PRESERVARR_PROMETHEUS_ENABLED` | `false` | Enable the optional Prometheus endpoint |
| `PRESERVARR_PROMETHEUS_TOKEN` | empty | Optional bearer token for the Prometheus endpoint |
| `PRESERVARR_INTEGRITY_SCHEDULE` | `true` | Enable the monthly full integrity scan |
| `PRESERVARR_INTEGRITY_INTERVAL_HOURS` | `720` | Hours between scheduled integrity scans |
| `PRESERVARR_INTEGRITY_QUARANTINE_DIR` | `$DATA_DIR/quarantine` | Folder for quarantined files |
| `PRESERVARR_INTEGRITY_CHECKPOINT_INTERVAL` | `100` | Files between saved progress checkpoints |
| `PRESERVARR_WATCH_INTERVAL` | `60` | Seconds between watch-folder checks |
| `PRESERVARR_LOGIN_MAX_ATTEMPTS` | `5` | Failed sign-ins allowed per IP and username |
| `PRESERVARR_LOGIN_WINDOW_SECONDS` | `300` | Window for the login throttle |
| `PRESERVARR_2FA_MAX_ATTEMPTS` | `5` | Invalid 2FA codes allowed per IP and user |
| `PRESERVARR_2FA_WINDOW_SECONDS` | `300` | Window for the 2FA throttle |
| `PRESERVARR_WEBAUTHN_RP_ID` | empty | Optional WebAuthn relying-party ID override |
| `PRESERVARR_WEBAUTHN_RP_NAME` | `Preservarr` | WebAuthn relying-party display name |
| `PRESERVARR_PORT` | `8787` | Reference port |
| `PRESERVARR_TIME_ZONE` | `UTC` | Time zone |
| `PRESERVARR_LANGUAGE` | `en-us` | Django language |
| `PRESERVARR_LOG_LEVEL` | `INFO` | Logging level |
| `PRESERVARR_FETCH_COVERS` | `true` | Download covers from Libretro thumbnails |
| `PRESERVARR_VALIDATE_COVERS` | `true` | Verify that covers return a real image |
| `PRESERVARR_COVER_TIMEOUT` | `10` | Timeout in seconds for cover lookup |
| `PRESERVARR_LIBRARY_SCAN` | `true` | Default state of the scheduled library scan |
| `PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS` | `24` | Default hours between automatic scans |
| `PRESERVARR_SCAN_HISTORY_DAYS` | `30` | Days of scan history shown in the interface |
| `PRESERVARR_IMPORT_HISTORY_DAYS` | `90` | Days of per-file import history kept (`0` keeps it forever) |
| `PRESERVARR_WORKERS` | `5` | Number of background tasks that can run in parallel |
| `PRESERVARR_HEAVY_WORKERS` | `1` | IO-heavy jobs (scans, imports, downloads, DAT updates, backups) allowed at once |
| `PRESERVARR_SQL_LOG` | `false` | Log every SQL statement at DEBUG level (development profiling only) |
| `PRESERVARR_API_THROTTLE_RATE` | `240/min` | Per-key rate limit for the REST API |
| `PRESERVARR_CSP_REPORT_ONLY` | `true` | Send CSP as Report-Only instead of enforcing it |
| `PRESERVARR_SESSION_AGE_HOURS` | `336` | Lifetime of persistent sign-in sessions (14 days) |
| `PRESERVARR_STRICT_OUTBOUND_URLS` | `false` | Block outbound URLs resolving to private/loopback/link-local addresses |
| `PRESERVARR_HTTP_TIMEOUT` | `30` | Default timeout for outbound HTTP requests without a specific setting |
| `PRESERVARR_MAX_RESPONSE_BYTES` | `16777216` | Maximum size for metadata, feeds, HTML, JSON, covers and webhook responses |
| `PRESERVARR_MAX_DOWNLOAD_BYTES` | `68719476736` | Maximum direct ROM download size (`0` disables the limit) |
| `PRESERVARR_MAX_IMPORT_BYTES` | `68719476736` | Maximum extracted/imported file size (`0` disables the limit) |
| `PRESERVARR_MAX_ARCHIVE_MEMBERS` | `5000` | Maximum files extracted from one import archive |
| `PRESERVARR_MAX_BACKUP_UPLOAD_BYTES` | `2147483648` | Maximum uploaded backup archive size (2 GiB) |
| `PRESERVARR_MAX_COVER_BYTES` | `10485760` | Maximum downloaded cover size (10 MiB) |
| `PRESERVARR_MAX_COVER_PIXELS` | `25000000` | Maximum cover image pixel count |
| `PRESERVARR_HTTPS` | `false` | Enable secure cookies, HSTS and SSL redirects |
| `PRESERVARR_SSL_REDIRECT` | `true` | Redirect HTTP to HTTPS when `PRESERVARR_HTTPS` is enabled |
| `PRESERVARR_HSTS_SECONDS` | `31536000` | HSTS max-age when `PRESERVARR_HTTPS` is enabled |
| `DJANGO_EMAIL_BACKEND` | console | Email backend for password resets |
| `DJANGO_EMAIL_HOST` | `localhost` | SMTP host |
| `DJANGO_EMAIL_PORT` | `25` | SMTP port |
| `DJANGO_EMAIL_HOST_USER` | empty | SMTP username |
| `DJANGO_EMAIL_HOST_PASSWORD` | empty | SMTP password |
| `DJANGO_EMAIL_USE_TLS` | `false` | Use STARTTLS |
| `DJANGO_EMAIL_USE_SSL` | `false` | Use implicit TLS |
| `DJANGO_DEFAULT_FROM_EMAIL` | `preservarr@localhost` | Sender address for reset emails |
| `PRESERVARR_SEARCH_WORKERS` | `4` | Concurrent game searches within a platform search |
| `PRESERVARR_WORKER_HEARTBEAT_SECONDS` | `30` | Worker heartbeat frequency and basis for recovering orphaned tasks |
| `PRESERVARR_STALE_JOB_HOURS` | `6` | Hours a queued or running job may stay unfinished before it is closed as timed out |
| `PRESERVARR_IMPORT_TIMEOUT_HOURS` | `24` | Hours a folder import job may run or wait before it is closed as timed out |
| `PRESERVARR_IMPORT_STALL_SECONDS` | `900` | Seconds without file activity before a stalled folder import is marked as failed with the current file |
| `PRESERVARR_DAT_SYNC` | `true` | Default state of the scheduled DAT synchronisation |
| `PRESERVARR_DAT_SYNC_INTERVAL_HOURS` | `24` | Default hours between checks of the same catalogue |
| `PRESERVARR_SCHEDULER` | `true` | Set to `false` to disable the in-process scheduler |
| `PRESERVARR_DAT_TIMEOUT` | `60` | Timeout in seconds for downloading a DAT |
| `PRESERVARR_ADMIN_USERNAME` | `admin` | Administrator user created by migrations |
| `PRESERVARR_ADMIN_PASSWORD` | `preservarr` | Initial password; change it in production |
| `PRESERVARR_ADMIN_EMAIL` | `admin@localhost` | Initial administrator email |
| `SCREENSCRAPER_DEVID` | empty | Application dev ID for ScreenScraper |
| `SCREENSCRAPER_DEVPASSWORD` | empty | Application development password |
| `SCREENSCRAPER_SOFTNAME` | `preservarr` | Software name registered with ScreenScraper |
| `IGDB_CLIENT_ID` | empty | Twitch application Client ID for IGDB |
| `IGDB_CLIENT_SECRET` | empty | Twitch application Client Secret for IGDB |
| `THEGAMESDB_API_KEY` | empty | API key for TheGamesDB metadata |
| `MOBYGAMES_API_KEY` | empty | API key for MobyGames metadata |

Instance settings (name, theme, language, renaming, etc.) are edited from **Settings** in the interface.

With `DJANGO_DEBUG=false`, Preservarr refuses to start while
`DJANGO_SECRET_KEY` is empty, the development default, or one of the
`change-me...` placeholders. Generate one with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

### Scheduled tasks

Preservarr includes a lightweight scheduler for periodic maintenance
(`apps/core/scheduler.py`). It does not need Celery, Redis or an external
cron: a daemon thread in the Django process checks due tasks every 30 seconds
and adds the work to the same background queue used by the web UI. The queue
keeps progress, cancellation and notifications, and a file lock makes sure
only one process runs the check when several Gunicorn workers are active.

Two tasks are available out of the box:

| Task | Default interval | What it does |
| --- | --- | --- |
| DAT update | 24 h | Refreshes the catalogue of every managed platform |
| Library scan | 24 h | Scans every managed platform folder for new or deleted ROMs |

Both start with a staggered first run (5 and 20 minutes after the database is
created) and can be enabled, disabled or assigned a different interval in
**Settings → Scheduled tasks**. Changes are saved in the database and affect
the next run; the panel also shows the next and last run. Set
`PRESERVARR_SCHEDULER=false` to turn the thread off, for example when an
external cron already drives the management commands.

### Language

The source language of the interface is **English**. Translations use the
standard Django/gettext system:

```text
locale/es/LC_MESSAGES/django.po
locale/es/LC_MESSAGES/django.mo
locale/es/LC_MESSAGES/djangojs.po
locale/es/LC_MESSAGES/djangojs.mo
```

Templates use `{% trans %}` and `{% blocktrans %}`, Python messages use
`gettext`/`ngettext`, and JavaScript uses Django's standard
`JavaScriptCatalog`.

To update the strings:

```bash
python manage.py makemessages -l es --no-wrap
python manage.py makemessages -d djangojs -l es --no-wrap
python manage.py compilemessages -l es
```

The compiled `.mo` catalogue is committed to the repository so the container
does not need build tools at runtime.

The language priority is:

1. the user preference stored in their profile;
2. the language selected in the header for the session;
3. the server default language in **Settings**;
4. `PRESERVARR_LANGUAGE` as the final fallback.

Only interface strings are translated: platform names, game titles,
descriptions and metadata are always shown exactly as they are stored in the
database.

Each user can change it from the header selector or from **Profile**. To add
another language, add its code to `LANGUAGES` in `preservarr/settings.py`, create
`locale/<code>/LC_MESSAGES/django.po` with `makemessages` and compile it with
`compilemessages`.

### SQLite and concurrency

Preservarr uses SQLite by default and automatically applies a configuration
designed to keep web requests and background jobs from colliding:

- **WAL**: allows reads while another process is writing.
- **WAL checkpoints**: `wal_autocheckpoint` runs every
  `PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT` pages (1000 by default, about 4 MiB),
  and `journal_size_limit` truncates the WAL back to
  `PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB` MiB (64 by default) after a
  checkpoint instead of leaving it at its historical peak size.
- **`busy_timeout`**: a write waits up to `PRESERVARR_SQLITE_TIMEOUT`
  seconds (30 by default) before returning `database is locked`.
- **`IMMEDIATE` transactions**: writes reserve the lock at the start,
  avoiding deadlocks caused by read-transaction upgrades.

If the error still appears on a busy server, increase
`PRESERVARR_SQLITE_TIMEOUT` (for example to `60`). Background jobs run with a
limited number of parallel workers (`PRESERVARR_WORKERS`), so this margin
covers normal competition between those jobs and web requests.

### SQLite maintenance

Preservarr schedules a weekly SQLite `ANALYZE` task
(`PRESERVARR_SQLITE_ANALYZE`, default `true`, interval
`PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS`, 168 h). It is skipped and retried
every 15 minutes while background jobs are queued or running, and it is only
enabled by default on SQLite (PostgreSQL uses its own `autovacuum`/`ANALYZE`).
It can be disabled or rescheduled from **Settings → Scheduled tasks**. WAL
checkpoints and `journal_size_limit` are handled automatically on every
connection.

Preservarr does **not** run scheduled `VACUUM`: it rewrites the whole database
and needs exclusive access. For small libraries no extra maintenance is needed,
but after large imports, catalogue rebuilds or many deletions it can help to
refresh query statistics and reclaim free pages.

`ANALYZE` is safe to run while the app is running, preferably with no large
background jobs active:

```bash
docker compose exec preservarr python -c \
  "import sqlite3; c=sqlite3.connect('/data/db.sqlite3'); c.execute('ANALYZE'); c.close()"
```

If the WAL file has grown unexpectedly after an incident, stop the app and
truncate it safely before restarting:

```bash
docker compose stop preservarr
docker compose run --rm --entrypoint python preservarr -c \
  "import sqlite3; c=sqlite3.connect('/data/db.sqlite3'); print(c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()); print(c.execute('PRAGMA integrity_check').fetchone()); c.close()"
docker compose start preservarr
```

`VACUUM` rewrites the database and needs exclusive access, so it is not
scheduled automatically and should be run occasionally (for example after
large deletions) with the app stopped:

```bash
docker compose stop preservarr
docker compose run --rm --entrypoint python preservarr -c \
  "import sqlite3; c=sqlite3.connect('/data/db.sqlite3'); c.execute('VACUUM'); c.close()"
docker compose start preservarr
```

If you use PostgreSQL, use its own maintenance tools instead; `VACUUM` and
`ANALYZE` are handled by autovacuum there.

### PostgreSQL

PostgreSQL generally performs better and scales further than SQLite. SQLite
uses a single-writer model and serialises writes from web requests and
background jobs; as the library grows or workers run concurrently, lock
waits and slower request/scan times become noticeable. PostgreSQL handles
that workload more efficiently and is the recommended backend for large
libraries, busy instances or multiple concurrent users. For a small personal
instance SQLite is still a perfectly adequate default.

For a multiuser or busier instance, set `PRESERVARR_DATABASE_URL` to a
PostgreSQL URL:

```bash
PRESERVARR_DATABASE_URL=postgresql://preservarr:secret@postgres:5432/preservarr
```

The SQLite-only `PRAGMA` options are not applied in that case. A minimal
Compose service looks like:

```yaml
services:
  postgres:
    image: postgres:17-alpine
    environment:
      POSTGRES_DB: preservarr
      POSTGRES_USER: preservarr
      POSTGRES_PASSWORD: secret
    volumes:
      - ./data/postgres:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U preservarr"]
      interval: 5s
      timeout: 5s
      retries: 10
```

Run migrations once after switching the URL. Changing the URL does not copy
existing SQLite data automatically; use the migration command below to keep
your users, settings, catalogue and history. Starting from a fresh database
and rescanning the library is also possible.

#### Migrating an existing SQLite database

The `migrate_sqlite_to_postgres` command copies an existing SQLite database
into the configured PostgreSQL database, including users, API keys, settings,
platforms, games, DAT catalogues, history and backup metadata. Files on disk
(ROMs, covers, DAT files) are not moved; they stay in the same data directory.

1. Stop Preservarr and create a backup (or copy `data/db.sqlite3` somewhere
   safe). The original SQLite file is opened read-only and is not modified.
2. Make sure the SQLite database has been migrated by the current Preservarr
   version (start the current release once with the SQLite backend).
3. Set `PRESERVARR_DATABASE_URL` to the PostgreSQL connection URL.
4. Run the migration:

   ```bash
   python manage.py migrate_sqlite_to_postgres \
     --source /path/to/data/db.sqlite3
   ```

   With Docker Compose:

   ```bash
   docker compose stop preservarr
   docker compose run --rm --entrypoint python preservarr \
     manage.py migrate_sqlite_to_postgres --source /data/db.sqlite3
   docker compose start preservarr
   ```

The command applies pending PostgreSQL migrations, verifies that the SQLite
schema matches the current version, copies all tables in foreign-key order
inside one transaction, rebuilds the full-text search index and advances
PostgreSQL sequences. It prompts before replacing data already in PostgreSQL;
pass `--force` for non-interactive runs. The target database must be dedicated
to this migration, and all Preservarr processes should be stopped while it
runs.

After verifying the PostgreSQL instance, update any backup workflow to use
PostgreSQL backups: a SQLite backup archive cannot be restored onto
PostgreSQL (and vice versa).

### Scaling and database choice

SQLite is the right default for a personal instance. Consider PostgreSQL when
the library reaches tens of thousands of games, several background workers run
continuously against the same tables, or the application receives frequent
concurrent writes from the web UI and the scheduler. PostgreSQL handles those
write conflicts better than SQLite's single-writer model and is in general the
faster, more scalable choice for a large or heavily used instance; migrating
existing SQLite data is supported as described above.

Workers can be tuned independently:

- `PRESERVARR_WORKERS` controls the total queue concurrency (default `5`).
- `PRESERVARR_HEAVY_WORKERS` caps IO-heavy jobs (scans, imports, downloads,
  DAT updates, backups) so they cannot occupy every worker (default `1`).
  Increase it only when the storage can handle parallel scans or imports.
- `PRESERVARR_SEARCH_WORKERS` controls concurrent indexer searches inside a
  platform search.

Catalogue counters, dashboard aggregates and platform counts are cached under
a revision key and refreshed automatically when the catalogue changes. If the
dashboard still feels slow on a very large library, check the slow-query
signal under **System → Health** before increasing worker counts.

### Backups

Administrators can create, download, restore and delete backups from
**System → Backups**, or run `python manage.py backup` from the command line.
Archives contain the database, cover art, DAT files and clone lists. The
database is stored in the native format of the configured engine:

- **SQLite** uses the online backup API and stores a complete `.sqlite3` file.
- **PostgreSQL** uses `pg_dump --format=custom` and restores with `pg_restore`.
  The Docker image includes the PostgreSQL 18 client tools; on a host install a
  matching `postgresql-client` package, for example `postgresql-client-18`.

Restoring replaces the live database and files. The archive is validated before
anything changes, a safety backup is created first, and a backup can only be
restored on the same database engine it was created from. The archive itself
contains credentials and API keys stored in the database, so keep the backup
directory private.

### Health checks

Administrators can inspect the latest check results and run a new round from
**System → Health**, or with `python manage.py check_health`. The checks cover
disk space, repeated background-job failures, stale managed DATs, download
clients, the metadata provider, indexers, and database locks or slow queries.
Alerts are in-app notifications and are also delivered through the configured
webhooks. Each webhook can subscribe to specific alert types; leaving every
type unchecked means it receives all of them. Thresholds and timing are
configured with the `PRESERVARR_HEALTH_*` environment variables.

For container/orchestrator probes:

- `GET /health/live` (or `/health/live/`) returns `200` with the version when
  the web process is running. It does not touch the database.
- `GET /health/ready` (or `/health/ready/`) checks the database, cache backend
  and data-directory write access, returning `200` when ready and `503` with
  per-check details otherwise.
- `GET /health/` remains available as the simple database connectivity check.
- All three endpoints are public so Docker/Kubernetes can call them without a
  session. The bundled Compose healthcheck uses `/health/ready/`.

### Historical metrics

A daily background task stores a snapshot with the number of files, library
size, games by status, per-platform growth, download activity and job
durations. The last 30 snapshots are shown on the **Metrics** page, and
`python manage.py snapshot_metrics` records one on demand. Snapshots are kept
for `PRESERVARR_METRICS_RETENTION_DAYS` days.

Each finished background job also records its duration, number of processed
files and processed bytes. The ten most recent jobs are listed under
**Recent job performance** on the Metrics page to help spot bottlenecks.

An optional Prometheus exporter is available at `/metrics/prometheus/`. It is
disabled by default and can be enabled with `PRESERVARR_PROMETHEUS_ENABLED=true`.
Set `PRESERVARR_PROMETHEUS_TOKEN` to require a bearer token or the
`X-Preservarr-Token` header.

### Library integrity

**System → Integrity** runs a full verification of every indexed file against
its DAT. A full pass reads the entire library and can take many hours, so it
saves a checkpoint every few files and resumes from it if the process stops.
It reports corrupt or unreadable files, duplicates, files linked to the wrong
game, unmatched files and missing expected DAT files. Individual issues can be
ignored or moved to the quarantine folder instead of being deleted.

The scheduled scan runs once a month by default (720 hours); the first
automatic run is scheduled one interval after the task is created. Set
`PRESERVARR_INTEGRITY_SCHEDULE=false` to disable it.
`python manage.py integrity_scan` runs or resumes a scan from the command
line, and `--new` starts a fresh pass.

### Full-text search

Game and file searches use a small backend-specific index:

- **SQLite**: FTS5 virtual table and triggers, with an `icontains` fallback if
  the SQLite build has no FTS5 support.
- **PostgreSQL**: a GIN index over `to_tsvector('simple', text)` and
  `SearchVector` queries.

The index is updated automatically when games and files are saved. Rebuild it
at any time with:

```bash
python manage.py rebuild_search_index
```

## Authentication and users

- The entire web interface (dashboard, games, library, settings) requires a
  logged-in session.
- Create the first user with `python manage.py createsuperuser` or from Docker:

  ```bash
  docker compose exec preservarr python manage.py createsuperuser
  ```

- `/login/`, `/logout/`, `/password-reset/` and `/health/` are public; `/api/`
  is outside the web login and uses `X-Api-Key`.
- Migrations ensure the initial administrator exists. Configure it with the
  `PRESERVARR_ADMIN_*` variables.
- The `seed_demo` command does not create users and does not overwrite
  authentication.

### Roles

Every account has a role, managed from **Users** in the sidebar (administrators
only):

| Role | Access |
|---|---|
| **Administrator** | Everything, including settings, users, API keys and maintenance mode. |
| **Editor** | Library, games, platforms, indexers, download clients and downloads. Cannot open instance settings or manage users. |
| **Viewer** | Read-only: can browse the library and change personal preferences, but cannot modify library data. |

Users created before this feature keep editing access (they migrate to
**Editor**). Accounts marked as staff or superuser always act as
administrators. The last active administrator cannot be removed, demoted or
deactivated. Administrative changes to settings, users and API keys, as well
as library actions, are written to **History** with the responsible user.

### Two-factor authentication and sessions

Each user can enable **TOTP two-factor authentication** from their profile,
either by entering the secret in an authenticator app or by using the
`otpauth://` setup link. Eight single-use recovery codes are shown when it is
enabled and can be regenerated by disabling and re-enabling 2FA with the
account password.

Users can also register **WebAuthn passkeys** from their profile and sign in
without typing a password. Passkeys require HTTPS (or localhost) and a browser
with WebAuthn support. The relying-party ID defaults to the request host; set
`PRESERVARR_WEBAUTHN_RP_ID` when the instance is reached through another
domain.

Login and 2FA verification are rate-limited by IP and account. The password
policy (minimum length and required character classes) and an optional
**Require 2FA or a passkey for administrators** switch are configured in
Settings. The requirement is disabled by default; when enabled, administrators
are redirected to their profile until they configure TOTP or a passkey.

The profile page also lists the user's active sessions with device, IP and
last-seen time, offers **Sign out other sessions**, and shows recent sign-ins.
Successful web, passkey and two-factor logins are recorded in **History** with
the responsible user. Password resets use the email configuration described
below.

Persistent session lifetime is configurable with
`PRESERVARR_SESSION_AGE_HOURS` (14 days by default). Changing a password,
resetting a password, enabling/disabling two-factor authentication or adding
and deleting passkeys invalidates the user's other sessions and rotates the
current session key. Deactivating or changing another user's password from the
user administration also signs that user out everywhere.

### Read-only mode

**Settings → Read-only mode** blocks changes from editors and viewers while
leaving the instance browsable. Administrators, and API keys with the `admin`
scope, can still make changes. This is useful during maintenance or while
migrating storage.

### Security headers

Safe defaults are enabled: `X-Content-Type-Options: nosniff`,
`Referrer-Policy: same-origin`, `X-Frame-Options: DENY`, HTTP-only session and
CSRF cookies, plus a restrictive `Permissions-Policy` and a Content Security
Policy. Django serves the CSP as **Content-Security-Policy-Report-Only** by
default so existing customisations do not break; set
`PRESERVARR_CSP_REPORT_ONLY=false` to enforce it. The bundled Nginx config
adds the same headers to `/static/` and `/media/` responses.

Set `PRESERVARR_HTTPS=true` behind HTTPS to enable secure cookies, HSTS and SSL
redirects.

### Outbound URL validation

Preservarr validates every URL used for webhooks, indexers, RomM, metadata
providers, direct downloads and download-client connections:

- Only `http://` and `https://` URLs are accepted, with a valid host and port.
- Requests use explicit timeouts and reject redirects to unsupported schemes.
- Text/JSON/feed/HTML/cover responses are capped by
  `PRESERVARR_MAX_RESPONSE_BYTES` (16 MiB by default). qBittorrent API
  responses use a separate, larger configurable cap
  (`PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES`, 128 MiB by default) because
  large torrent listings and file lists can exceed the generic limit.
- Direct ROM downloads are capped by `PRESERVARR_MAX_DOWNLOAD_BYTES` (64 GiB by
  default; set `0` to disable).
- Downloaded covers must be valid images below `PRESERVARR_MAX_COVER_BYTES`
  and `PRESERVARR_MAX_COVER_PIXELS`.
- Import archives are capped by `PRESERVARR_MAX_IMPORT_BYTES` and
  `PRESERVARR_MAX_ARCHIVE_MEMBERS`; backup uploads and DAT/clone-list uploads
  also have size and format checks.
- Internal service names such as `http://gluetun:8888` and LAN IP addresses are
  **allowed by default**, because self-hosted services commonly live on the
  same Docker network.
- Set `PRESERVARR_STRICT_OUTBOUND_URLS=true` to reject hostnames that resolve to
  loopback, private, link-local or reserved addresses. Keep it disabled if
  Preservarr talks to services on your local network.

### Email

Password reset messages use Django's email settings. By default they are
printed to the container log (`console` backend), which is enough for a local
instance. Configure SMTP with `DJANGO_EMAIL_*` variables to send real email.

## Games section

The *Games* section works as a catalogue browser generated from the DAT files:

1. The home page lists managed platforms with total, owned, missing and downloading games.
2. Entering a platform shows **all games from its DAT**, not only those already on disk. Games without files are shown as **Missing**.
3. The **Owned / Missing / Downloading** filters affect the listing and show real-time counters.
4. The listing can be viewed as **Posters** or as a **table**.
5. The global header search searches across all platforms.

The **Add game** option no longer exists: the catalogue is fed by the DAT files
and new games appear when the platform is synchronised. Existing games keep
their status, files and metadata.

Most platforms download their DAT from the libretro mirror automatically,
including Amstrad CPC (TOSEC), Sinclair ZX81, DOS, ScummVM, Neo Geo MVS and
the libretro-maintained console DATs. Arcade (MAME) instead uses the pinned
MAME version workflow described in [Arcade / MAME](#arcade--mame). For a
platform without an automatic source, open its page and use **Import DAT** to
upload a `.dat` or `.xml` file (and, optionally, a Retool clone list). The same
import is available from the command line:

```bash
python manage.py import_dat --platform snes --file snes.dat
```

### 1G1R and region priority

**Settings** contains a sortable list of regions for 1G1R. Regions can be added
and reordered by dragging; the first one has priority. Platforms use that
global list by default.

In each platform's **Edit** screen you can clear
**Use global 1G1R regions** and define a custom order for that platform.

The catalogue listing applies the platform filters in this order:

1. **1G1R** (when enabled): for each game, the release from the highest
   region in the priority list is kept. A regional variant that already has
   files on disk is always preferred as the representative, so importing or
   scanning another region never creates a duplicate copy of an owned game.
   Region and language tags are ignored when grouping, but revision and
   edition tags are kept for the next step.
2. **Group game versions** (when enabled, the default): all releases of the
   same game become one catalogue entry with a clean title (`Bubble Bobble`,
   not `Bubble Bobble (+3)`), and the best build is kept. A build that already
   has files on disk is always preferred as the representative, even when it
   comes from another region or is an earlier prototype/revision. With 1G1R
   active, revisions from different regions are grouped together. The order
   is:
   - the region priority first, matching the active 1G1R order;
   - a final release over a revision, a revision over a prototype and a
     prototype over an alternate/hacked build;
   - the highest revision (`Rev 3` over `Rev 1`) and the highest prototype
     (`Proto 3` over `Proto 1`);
   - the highest version (`v1.10` over `v1.9`);
   - a clean or verified dump (`[!]`) over one with `[a]`, `[t]`, `[h …]`,
     `[tr …]`, `[b]`, `[o]`, `[u]` or `[p]`;
   - the title as the final tie-breaker.

With version grouping active, the priority list still acts as a hard filter:
games released only outside those regions are excluded. Version grouping only
chooses the best build inside each kept regional group. Edition qualifiers such
as `(Retro-Bit Generations)`, `(Namco)` or `(Tengen)` remain separate.

The filters are enabled or disabled with **Enforce 1G1R (hard filter)** in
**Settings** and with two independent per-platform checkboxes in the platform
**Edit** screen:

- **Group regional variants (1G1R)**.
- **Group game versions**. Disable it to keep every DAT release, including
  hacks, translations, prototypes and alternate dumps, as its own game.

Changing the region priority or either checkbox recalculates the catalogue
immediately. Games with files on disk are never deleted from the database; if
a filter excludes one, it is hidden from the listing but its files stay safe.
Missing games that no longer pass the filters are removed.

In the platform catalogue, **More actions → Remove duplicates** opens a
preview of owned files that share a release family under the active filters,
including several regional variants, revisions, prototypes or duplicate
payloads linked to the same game. It lists the preferred release kept for
each game, the lower-priority files to remove and their total size. Each row
has a checkbox to choose exactly which duplicates are deleted, and an
**Ignore** action that saves the skipped duplicate so future previews do not
propose removing it again (for example, regional versions you deliberately
keep side by side). Nothing is touched until **Delete duplicates** is
confirmed; while the files are removed the modal shows a live progress bar
with the current file, then reloads the catalogue. The kept release follows the configured 1G1R region
priority and version ranking, and all discs of a multi-disc set are kept
together. Clone groups and `cloneof` relations from the DAT take precedence
when deciding whether two titles are variants of the same game, so localized
names are not merged just because they share a filename prefix. Disc, tape and
side markers (`Disc 1`, `Tape 1 of 2 Side A`, `Side A`, `- Side A`, `Part 2`)
are recognized in file names and DAT entries as parts of one release and kept
together. Multi-file games such as arcade sets keep all of their ROM files as
one release, and duplicate matching uses the linked catalogue game and file
format so shared ROM names or CRCs from other games are not treated as copies.

### Selective monitoring

When adding a platform from **Platform catalog**, the configuration form
offers, among others, these monitoring options:

- **Monitor all games**: marks all games on the platform as monitored and
  makes new DAT games monitored when they appear.
- **Use unowned games as search targets**: uses unowned games as search
  targets. There is no separate *Wanted* status: any monitored game that is
  missing is shown as **Monitored** and is what the indexers should search
  for. It requires configured indexers and download clients.

The *Wanted* status has been removed: **Monitored** replaces it in the
interface. A monitored game without files appears as *Monitored*; an unmonitored
one appears as *Missing*, and one with files is shown as **Owned**.

The status is internal and managed by the application (scanner, downloads and
monitoring): it cannot be edited from the game page or the API.

In a platform's catalogue, the **table view** shows an eye icon to the left of
each game name: orange when monitored and greyed out with a strike-through when
not. Clicking it enables or disables monitoring instantly, without reloading
the page.

### Direct downloads and indexers

**Interactive search** opens a modal over the current page (also from the ROM
list icons), starts the search in the background and appends releases as each
source responds. Clicking **Download** queues the download via AJAX without
leaving the page. Preservarr imports it using the platform's configured format,
rescans it and sends a notification when finished.

Platforms that mix normal ROMs and disc images can store them differently: the
**Import format** applies to regular files and **Disc image format** to ISO,
CUE, CHD, CSO and similar sources. Each type has its own compression level.
When the disc format is CHD, the level is replaced by an ordered list where you
can add and drag up to four `chdman` codecs (zlib, zstd, lzma, huff, flac and
the CD variants cdzl, cdzs, cdlz and cdfl), or leave it automatic. CD codecs
only apply to CUE/CD images.

**Automatic search** finds and chooses the best release without intervention.
It scores title, region, torrent path/console and expected size according to
the DAT, penalising protos, hacks, betas and unwanted variants. The platform is
read from the torrent path, the indexer's console field or a console tag in the
title; a release that confidently belongs to another console is rejected, and
so is one whose size is far from the DAT entry. If every result is for another
console the search reports no suitable release instead of downloading the wrong
game. Interactive search hides releases clearly meant for another console and
lists results with an unknown console after the ones that match the platform.
It also detects torrents already in the download queue, even when they belong
to another game: their row shows the real state and progress, and the button
adds the new file to that torrent instead of creating a duplicate.
It is available on the game page and in the platform listing. From the
platform you can also run **Auto search** to search for all monitored games
that are missing.

- **Internet Archive** is the main direct provider: it searches by title and
  DAT regional variants, and only accepts files whose normalised name matches
  exactly to avoid romhacks or sequels.
- **MiNERVA** searches its API and returns magnet links. The search asks for
  the matching console and a plausible maximum size, and the ROM detail page
  is read to confirm its console and real size. Torrents are sent to
  qBittorrent and appear in **Download queue**.
- **Prowlarr**: from the indexer list, **Import from Prowlarr** reads its API
  and creates a local indexer for each Prowlarr indexer. Searches are delegated
  to Prowlarr (`/api/v1/search`) and torrent results are sent to qBittorrent.
  Console tags in the release title are also used to reject another platform.
  This lets you reuse the modules/scrapers you already have in Prowlarr
  without reimplementing them.
- **Importer**: from the indexer list, **Importer** walks a mixed folder and
  calculates the CRC of each ROM, archive or disc image. It looks up that CRC
  in the DAT files of all managed platforms and imports it into the matching
  platform folder, without having to separate files by console. It applies the
  active 1G1R and version filters before importing: a file whose DAT entry is
  not part of the current catalogue is reported as unmatched and is not
  imported. The import mode can be **copy** (normal compression), **move** or
  **hardlink**; move and hardlink keep the original file, and hardlink warns
  and falls back to a copy when the source and library are on different
  filesystems. Interrupted imports keep a completed-file checkpoint and resume
  without hashing completed files again; a file interrupted partway through a
  shared set is retried. The importer shows live counters for imported,
  skipped, duplicate, unmatched, failed and auto-completed results, and the
  history keeps one row per action so a shared source can be listed for every
  game it fed. Multi-disc games import every disc instead
  of stopping at the first one; Preservarr detects the disc/side/part order,
  lists CUE descriptors instead of their BIN tracks, generates an `.m3u`
  playlist when two or more discs are present and warns when the imported
  discs do not cover every DAT disc entry. **Preview** reports which files are
  ready, duplicated or unmatched before anything is copied. Files whose CRC is
  already in the library are skipped, as are different regions, prototypes or
  revisions of a game that is already owned (missing discs/sides of a
  multi-part set are still imported and downloadable). The destination name follows the
  configured renaming rule (DAT name, game title, original name or a custom
  pattern), and `import_priority` decides which platform wins when a CRC
  matches several. The same importer can watch a folder in Settings and run
  automatically; copied source files are moved to a processed subfolder.
- **Generic HTML scraper**: configure a search URL containing a `{query}`
  placeholder and CSS selectors for the result rows, title, link, optional size
  and optional filename. Preservarr fetches the page, resolves relative links
  and turns each row into a release. Magnet links are detected automatically;
  other links use the indexer's protocol.
- **Torznab and RSS** are queried directly: Torznab uses its `/api` endpoint,
  and RSS reads the configured feed. Magnet/torrent links are sent to the
  configured download client.
- Preservarr only handles torrents and direct downloads.

**Download clients** supports **qBittorrent**, **Transmission** and **Deluge**.
Configure host, port, SSL and credentials. qBittorrent additionally accepts an
optional category and a **qBittorrent 5.2+ API Key** (sent as
`Authorization: Bearer`, skipping the cookie login). Transmission uses HTTP
Basic authentication and its JSON-RPC endpoint; Preservarr handles the
session-id handshake automatically. Deluge uses its Web UI JSON-RPC endpoint
and password authentication.

- **Remote path**: the path as the download client sees it, for example
  `/downloads`.
- **Preservarr path**: the same folder as Preservarr sees it, for example
  `/data/downloads` in Docker or `./data/downloads` locally.

Both fields form the mapping and must be filled in together. If the download
client and Preservarr see exactly the same path, leave them empty.

Use **Test connection** to check access to the selected client.

Neither client offers callbacks, so Preservarr runs an in-process background
worker that polls faster while downloads are active and idles when the queue is
empty. If no clients are enabled it returns immediately, and only one Gunicorn
worker takes the polling lock. The queue moves from *Queued* to
*Downloading* and then to *Completed*. When finished, the content is copied to
the platform folder and scanned automatically.

To avoid overloading its Web API, the sync keeps a cached local listing and,
when every item has an infohash, requests only those torrents instead of the
full listing. The authenticated session is also reused between calls. The cache
is refreshed every `PRESERVARR_QBITTORRENT_CACHE_SECONDS` seconds;
**Refresh queue** bypasses it and reconciles the queue immediately. In addition,
a platform automatic search groups all found downloads and torrents into a
single job with per-ROM progress and a single notification when finished.

Downloads are handled without fighting the user:

- If the torrent is already in the client, Preservarr only raises the
  requested file to priority 1 and starts it. It never pauses, re-adds or
  changes the other files of a torrent it did not create.
- With qBittorrent, a new magnet is added with the `MetadataReceived` stop
  condition so it pauses itself as soon as the file list is known. With
  Transmission, the paused magnet is started only long enough to resolve its
  metadata, then stopped before the requested file is selected. In both cases
  the unused files are disabled, the requested one is enabled and the download
  starts.
- A file is only imported once the client reports the torrent as completed,
  verified and with nothing left to download, so an incomplete ZIP is never
  processed.

Connection failures are retried and do not mark the ROM as failed. In the
notification panel, active tasks of the same type and platform are also shown
as a single entry (`Game download: <platform>`), with aggregated progress.

In the queue, items in the **Failed** state have an individual **Retry** button
and the **Retry failed (N)** button retries all failed items at once, without
having to search for them again. Transient failures (a missing or not yet
written file, a damaged or incomplete archive, or a client/network error) are
retried automatically with progressive backoff (1 min, 5 min, 15 min, 1 h and
6 h), up to five automatic retries. Permanent failures, such as a ROM whose CRC
does not match the DAT, a file that is not part of the expected set, or an
unsupported source, stay **Failed** without an automatic retry schedule. If the
file already exists in the library the queue item ends as **Skipped** instead.
Items that exhaust their automatic retries also stay **Failed** until you press
**Retry**, which resets the retry counter.

You can also force a synchronisation with:

```bash
make sync-downloads
```

Dynamic pages use **SSE**, not browser polling:

- download queue: `/downloads/queue/events/`;
- notifications and job progress: `/notifications/events/`;
- platform table and counters: `/games/platform/<id>/events/`;
- platform home counters: `/games/events/`;
- indexer search: `/games/<id>/releases/<job>/events/`.

Events are only sent when the snapshot changes. The frontend closes all
`EventSource` connections when navigating, reloading or leaving the page and
suspends them when the tab goes to the background, reopening them when it
becomes active again. In addition, each stream has a maximum lifetime of 30 s
and the browser reconnects automatically. This prevents orphaned connections
from piling up after many F5 presses and avoids consuming threads for inactive
tabs. The production server uses Gunicorn with `gthread` workers (3×16 threads)
to keep several SSE connections open without blocking normal requests. The old
JSON endpoints are kept as a fallback for browsers without `EventSource`.

### File renaming

A platform's listing includes the **Preview renaming** button. It opens a modal
with the list of ROMs linked to games and shows the current name, the proposed
name (based on the original DAT ROM name, preserving the folder and extension)
and the status of each file. Files that already have the correct
name are marked as *Already correct*; files that would collide with another
file or whose original no longer exists are marked as conflicted or missing and
are not touched.

The **Do it** button applies the renames that are ready to change, updates the
indexed library paths and records a history event.

## Arcade / MAME

Arcade is managed as a **versioned MAME catalogue of complete ROM sets** instead
of the old consolidated Libretro `MAME.dat`. Every runnable non-BIOS/non-device
machine is one `Game` whose identity is `short_name` and whose display title is
the MAME `description`; the expected archive is `<short_name>.zip`. Arcade
ignores 1G1R, regional grouping and revision grouping. Clones remain separate
games linked as parent/clone dependencies and are never merged or deleted as
duplicates. BIOS and device machines are not listed as games; they appear as
dependencies with `nodump`/`baddump`/optional states on the game page.

### Pinned version and set layout

On the Arcade platform page, **MAME catalogue** shows the pinned MAME version,
the set layout, the DAT source, the latest available progetto-SNAPS version,
the cached package and checksum. Nothing changes automatically: **Check
available versions** refreshes the version list, and **Preview update**
queues a background job that downloads/caches the selected version when needed
and opens an impact preview (machines added/removed, DAT counts, layout change
and preserved library files) from a progress page before you confirm.
Confirming queues a second background job and returns immediately; the
notification panel shows progress and notifies you when the change finishes,
avoiding HTTP timeouts during large DAT processing. Switching versions or
layouts never modifies or deletes files in the library; files whose machine
disappeared from the new DAT remain indexed as unmatched on disk, and previous
cached versions are kept.

Supported set layouts are:

- **`non-merged`** (default): each ZIP is self-contained, including ROMs merged
  from parents, BIOS and referenced devices.
- **`split`**: parent/BIOS/device members with `merge` are left to their
  external dependency archives; the game page marks those dependencies as
  **External archive**.
- **`merged`**: parent and clone ROMs are combined in the parent archive
  (`<parent_short_name>.zip`, or `<parent_short_name>/<disk>.chd` for CHDs);
  shared `merge` entries are stored once and BIOS/device/`romof` dependencies
  remain external archives. Clone catalogue entries use the parent archive,
  so a single parent ZIP completes its whole parent/clone family. Repository
  preview shows the source archives explicitly before applying the layout.

The main source is progetto-SNAPS (`MAME <version>.dat`, cached per version
with its SHA-256 checksum). You can also upload a ListXML/DAT, import it from a
custom URL, or import a local XML generated elsewhere with `mame -listxml`
without running MAME on the server:

```bash
python manage.py import_mame_xml \
  --platform arcade --file /path/to/mame.xml \
  --mame-version 0.289 --set-layout non-merged
```

### Verification, completeness and dependencies

Scanning or integrity verification checks the whole `<short_name>.zip` against
`MameSetResolver` and the pinned MAME DAT: every member is inspected and
compared by name, size, CRC32 and SHA1/MD5 when published. The result is stored
per member in `GameFileMember` as valid, missing, extra, hash mismatch, size
mismatch, known `nodump`, optional missing or unknown machine/incompatible
version. Required missing members, extras, wrong hashes/sizes and conflicts
mark the set invalid; `nodump` and optional omissions do not.

The game detail page shows an overall set badge (**Complete set**,
**Incomplete set**, **Partial set**, **Unverified set** or **No archive**),
the pinned MAME version/layout, expected archive, required/optional/`nodump`
and CHD counts, dependencies, known file states, member totals and the list of
missing/mismatched/extra members and missing CHD images. The integrity scan
refreshes the same member rows, reports missing Arcade members and required
CHD disks separately, adds MAME version/layout and member details to issues,
and matches Arcade files by `short_name` rather than by descriptive title.

Software lists remain explicitly out of scope.

### Import, search and duplicates for Arcade

- A complete ZIP is verified as a set and installed unchanged as
  `<short_name>.zip` (or the parent `<short_name>.zip` in `merged` layout);
  its members are never recompressed or rewritten.
- MAME CHD images are verified on import and installed in the standard layout
  `<short_name>/<disk_name>.chd`; both direct downloads and the folder
  **Importer** recognise `.chd` files by their CHD hashes (or the unique disk
  name), even when the download file name differs.
- Loose ROM files (including BIOS/device ROMs of `non-merged` sets) are
  accumulated member by member into the canonical ZIP until the set is
  complete. Partial ZIPs accumulate their valid members too. A fragment is
  never accepted as a complete game: it stays invalid with its missing members
  listed, and can be completed later. A ZIP with all ROMs is still incomplete
  until every required CHD disk is present and valid.
- Both direct downloads and the folder **Importer** recognise Arcade sets,
  CHD disks and loose members, including MAME extension names such as `.6e`.
- Automatic and interactive searches are enabled for incomplete owned sets.
  They query the specific missing ROM or CHD disk names (for example
  `pacman.6e` or `disk1`) as well as the `short_name`/full set, choose either
  a missing member/disk or the whole set, and reject releases for members
  already present. Platform auto-search includes incomplete owned Arcade sets.
- MAME sample ZIPs are detected and installed in `samples/<sampleof>.zip` by
  direct/folder imports; renaming also moves them there.
- **Preview renaming** renames an Arcade ZIP to `<short_name>.zip` (the parent
  short name in `merged` layout) without touching the archive bytes or its
  members, and moves CHD files to `<short_name>/<disk_name>.chd` without
  touching their bytes.
- Arcade duplicate cleanup only proposes exact copies of the same set (same ZIP
  member names, sizes and CRCs, or identical non-ZIP bytes) and never proposes
  deleting clones or different sets.

The legacy Libretro Arcade catalogue is detected and migrated with a
non-destructive preview: unambiguous previous `Game` rows keep their metadata,
status and linked files, while ambiguous/unmatched legacy files stay on disk as
unmatched without deleting anything.

## Predefined platforms

Preservarr does not allow creating custom platforms. The catalogue is loaded
from the official RomM list (454 entries) through migrations and kept in sync
on every `migrate`.

- **Platforms** shows only the platforms you have chosen to manage.
- **Platform catalog** shows the entire catalogue with search and
  *All / Managed / Available* filters.
- **Add** opens the full platform configuration form. When confirmed, the
  platform becomes managed and its DAT is downloaded automatically. **Remove**
  stops managing it without deleting games or files.
- Each platform's `slug` and folder match RomM's, making it easy to reuse the
  same library structure.
- The **destination folder** is configured once in *Settings*. Each managed
  platform automatically creates its subfolder using the name RomM uses for
  that platform.
- The subfolder can be changed from the platform's **Edit** screen; the rest of
  the data (name, slug) still comes from the catalogue.
- You can adjust ROM extensions, BIOS requirements, monitoring and the
  **Group regional variants (1G1R)** and **Group game versions** options from
  the platform editor.
- Each platform has an **import format** (ZIP by default) and a **compression
  level** from 0 to 9. Available formats depend on the extensions: ZIP/7z
  always; CHD for disc platforms; CSO/ZSO for platforms that accept ISO.

### Import and conversion

When importing a download, Preservarr:

1. Reads ZIP, 7z, CSO, ZSO or CHD payloads in bounded chunks, without extracting
   complete archive members to temporary files when compressing ZIP, 7z, CSO
   or ZSO destinations. (CHD creation still hands a seekable input file to the
   external `chdman` tool.)
2. Identifies the ROM by name or CRC against the DAT.
3. Compresses or converts it into the platform's configured format in blocks.
4. Stores it **directly** in the platform's library folder, using the DAT name,
   without preserving torrent subfolders. If the source already matches the
   destination format (for example a same-named ZIP/7z archive, CSO, ZSO or
   CHD), it is copied without decompressing and recompressing it.

Existing files are not overwritten. Imports index only the files they wrote
rather than rescanning the entire platform, so importing many downloads does
not repeatedly walk the whole library. Folder imports also resolve the DAT
entry and game per file with targeted CRC/title queries and a small bounded
verifier cache, instead of loading every platform's full DAT and catalogue
indexes into memory.

7z archives are created, inspected and read with `py7zr`. If an archive uses a
compression method that `py7zr` cannot decode (such as BCJ2), the import fails
with a message asking you to extract that archive manually before importing it.
- Platform icons come from the
  [RomM](https://github.com/rommapp/romm) project and Libretro/RetroArch. Full
  attribution is available in
  [`static/platforms/icons/ATTRIBUTIONS.md`](static/platforms/icons/ATTRIBUTIONS.md).

The catalogue lives in `apps/platforms/data/romm_platforms.json`. If RomM adds
new platforms, simply extend that file and run `migrate` so they appear as
available.

## Scanning the library

1. Set the **destination folder** in *Settings* and enable the platforms you
   want to manage from *Platform catalog*.
2. Run the scanner:

```bash
python manage.py scan_library
# only one specific internal folder (RootFolder id)
python manage.py scan_library --root 3
# without calculating CRC32 (faster)
python manage.py scan_library --no-hash
# without looking for covers during the scan
python manage.py scan_library --no-covers
# re-verify every indexed file instead of only new or changed files
python manage.py scan_library --full
# only folders without a recent scan
python manage.py scan_library --due
```

You can also start a platform scan from its game listing with the **Refresh**
button. The job runs in the background and notifies you through the
notification bell when finished. Scans are incremental by default: files that
are already indexed with the same size are not read again, because their CRC
cannot change. Use the **Full scan** entry in the platform's more-actions menu
to re-verify every file, for example after changing the platform DAT.

Preservarr creates one subfolder per platform inside the destination, using
RomM's folder name. If you change the destination or the subfolder, paths are
updated without losing file records or scan history.

The scanner:

- Walks the folder respecting the extensions configured for the platform.
  Compressed formats are also accepted automatically:
  - **ZIP** and **7z** on any platform with defined extensions.
  - **CHD** on platforms that use disc images (ISO, CUE, GDI, CDI…).
  - **ZSO** on platforms that support ISO (for example PSP or PS2).

  A NES, for example, accepts `.zip` and `.7z` but not `.chd` or `.zso`, because
  it does not work with ISO images.
- Skips files that are already indexed and keep the same size, so a normal scan
  only reads new ROMs. A file whose size changed is verified again.
- Records each file as a `GameFile` with its size and CRC32.
- Verifies the **actual ROM CRC** against the platform DAT:
  - For normal files (including ISO) it calculates the CRC of the ROM itself.
  - For ZIP and 7z it uses the CRC of the extracted member, not the container.
  - For **CSO and ZSO** it decompresses block by block in memory and calculates
    the CRC of the resulting ISO, discarding each block after processing it.
  - For **CHD** it extracts bounded blocks with `chdman`, processes them in
    memory and releases them. For CD CHDs it compares each track (including the
    Redump pregap) with the DAT entries; for DVD CHDs it compares the complete
    ISO.
  - Marks each file as **Valid**, **Invalid**, **Unverified** or **Can't verify**.
  - Descriptor files (`.cue`, `.gdi`, `.m3u`) are marked as
    **Unverified**: their tracks are verified separately.

  CHD verification requires `chdman` (the `mame-tools` package on Debian and
  derivatives). The Docker image already includes it.
- Tries to associate it with a game by normalised title (ignoring tags such as `(USA)` or `[Rev 1]`).
  If the title does not match but the CRC does, it uses the DAT entry to link the game.
- Marks the game as `Owned` when it finds a match.
- Removes `GameFile` records whose file is no longer on disk. If the game is
  left without files it returns to `Missing` and, with **Unmonitor deleted**
  enabled, it is unmonitored.
- Stores a record in `LibraryScan` and another in `History`.
- If it imports a new file for a game without a cover, it looks one up
  automatically. Existing games are not looked up again on every scan; use
  **Update covers** for that.

The in-process scheduler queues a scan for every managed platform by default
every 24 hours. The interval and the enabled state are configured in
**Settings → Scheduled tasks**; the task runs on the same background queue as
manual scans. The older environment variables
(`PRESERVARR_LIBRARY_SCAN`, `PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS`) only seed
the initial values on a new database. Outside Docker, the command remains
available for cron if you prefer to drive it yourself:

```cron
30 3 * * * cd /path/to/preservarr && .venv/bin/python manage.py scan_library --due
```

## Covers

Covers are fetched from the
[Libretro thumbnails](https://github.com/libretro-thumbnails) collection, which
uses No-Intro names compatible with RomM. Each image is **downloaded and stored
inside `data/media/covers/<platform>/` in WebP format**; the database only
stores the relative path and the container's Nginx serves the image from
`/media/`.
No external links are used in any listing. Each cover is downloaded, converted
and registered in the database immediately, so an interruption does not lose
the ones that were already ready.

The same function is used in every flow:

- When **adding or editing** a game, if it has no cover, one is looked up.
- During `scan_library`, for games that receive a new file.
- With each platform's **Update covers** button, which updates **the entire
  platform**, not just the visible page: it fills in missing covers and checks
  existing ones, removing broken images or Git LFS pointers and replacing them
  with another valid variant when possible. The job is queued and runs in the
  background, showing **Covers queued…** or **Updating covers…** while it is
  running. Several platforms can be processed in parallel according to
  `PRESERVARR_WORKERS`. External URLs from older versions are downloaded and
  converted to local files automatically.
- From the game page with **Update cover** (only if missing or broken) and
  **Force cover** (ignores the current URL and looks up again).
- From the command line for all platforms:

```bash
python manage.py update_covers
# only one platform
python manage.py update_covers --platform snes
# also refresh covers that already exist
python manage.py update_covers --all
# convert old external URLs into local files, without looking for new ones
python manage.py localize_covers
# recompress existing local covers to WebP
python manage.py optimize_covers
# recalculate the stored catalogue according to the current 1G1R filter
python manage.py apply_one_game_one_rom
```

A platform's button only modifies games on that platform and does not allow
queueing two jobs for the same platform. The `update_covers` command without
`--platform` does walk every managed platform; use `--platform <slug>` to limit
it. Multi-platform tasks are processed as a queue, with up to
`PRESERVARR_WORKERS` in parallel.

While tasks are active, the notification bell shows a progress bar with the
number of games processed. When finished, the task creates a notification with
the result and links back to the platform. The bell shows the number of unread
notifications, allows marking them all as read and periodically checks for
updates, so it also shows a toast if you end up browsing another section.

### External notifications

Administrators can add external endpoints from **Settings → External
notifications**:

- **Generic JSON**: receives a JSON body with the notification title, message,
  level, URL and timestamp.
- **Discord**: paste the Discord webhook URL.
- **Telegram**: use the bot's `sendMessage` URL and provide the chat ID.
- **Email**: provide a destination address. Messages use the Django
  `DJANGO_EMAIL_*` backend configured for the instance.

Each webhook has a minimum level and can be disabled independently. Deliveries
run in the background, retry transient failures and are stored so an app
restart does not lose queued messages. A file lock ensures only one Gunicorn
worker processes deliveries.

## Metadata

Text metadata (description, developer, publisher, genre and year) can be
fetched from [ScreenScraper](https://www.screenscraper.fr/),
[IGDB](https://www.igdb.com/), [TheGamesDB](https://thegamesdb.net/),
[MobyGames](https://www.mobygames.com/) or reused from an existing
[RomM](https://romm.app/) instance. For ScreenScraper, the API is authorised
with **application** credentials (`devid`, `devpassword` and software name),
which belong to the developer account registered for Preservarr and **do not
appear on the normal member page**. They are usually provided by the
installation itself through the `SCREENSCRAPER_DEVID`,
`SCREENSCRAPER_DEVPASSWORD` and `SCREENSCRAPER_SOFTNAME` variables, so you do
not have to fill them in. In **Settings** you only need your ScreenScraper
member username and password if you want to increase the quota; they are
optional.

- **Metadata provider** lets you choose **ScreenScraper**, **IGDB**,
  **TheGamesDB**, **MobyGames**, **RomM** or **Demo metadata**.
- With **IGDB** you need a Twitch application's **Client ID** and **Client
  Secret**. Preservarr obtains an app token automatically, finds the matching
  IGDB platform and reuses the description, developer, publisher, genre and
  year. IGDB summaries are only available in English, so the metadata language
  has no effect on them.
- With **TheGamesDB** you only need a free **API key** from
  `api.thegamesdb.net/key.php`. Preservarr caches its platform, genre,
  developer and publisher tables, searches games by name and platform and
  reuses the overview, developer, publisher, genre and release year.
- With **MobyGames** you need an API key from `mobygames.com/api/`. Preservarr
  caches its platform list and imports the description, genres and release
  year. The games endpoint does not expose companies, so developer and
  publisher are left unchanged. MobyGames limits requests to about one per
  second, so updating a large platform takes longer.
- With **RomM** you only need to provide the base URL (`http://romm:8080`) and
  an API Key with read permission. Preservarr finds the platform in RomM,
  downloads the ROM listing once and reuses the description, developer,
  publisher, genre and year. If the ROM is not matched in RomM, nothing is
  invented: the existing local value is preserved.
- If RomM uses a self-signed certificate, enable **Ignore RomM SSL
  certificate**. This is intended only for trusted servers.
- The **Test metadata API** button saves the configuration and tests the
  selected provider (ScreenScraper, IGDB, TheGamesDB, MobyGames or RomM),
  showing a message with the result.
- Demo mode generates descriptions and local data, without network access or
  credentials, to test the queue, progress and interface during development. It
  is only selectable when `DEBUG=true` and is never used outside debug mode.
- **Metadata language** selects the language for synopses and genres. If a game
  has no translation, English is used and, if that is also missing, the only
  available text.
- Each platform's **Update metadata** button refreshes all of its games in the
  background, with a progress bar and a notification when finished.
- Changing the language in *Settings* automatically queues the managed
  platforms to download the texts again in the new language.
- Only the fields returned by the selected provider are overwritten; if a game
  is not found or does not have a value, the local value is preserved.

```bash
# update metadata for all managed platforms
python manage.py update_metadata
# only one platform
python manage.py update_metadata --platform snes
```

With ScreenScraper and IGDB requests are sequential to respect their limits,
and a large platform can take a while. With RomM the platform's ROM listing is
downloaded once and matching is done locally. In both cases the job runs in the
background.

Each platform's file list is cached in memory for one hour, so updating a whole
collection downloads the index only once. If the instance has no internet
access, disable the feature with `PRESERVARR_FETCH_COVERS=false`; games keep
their initials as a fallback.

### RomM synchronisation

With the RomM URL and API key configured, the **Sync from RomM** button on the
**Platforms** page opens a dedicated sync page:

- Choose **all managed platforms** or a single one.
- Choose whether to **create missing games**, **update metadata**, **link
  local files** and whether to run a **dry run**.
- A dry run reports what would be created and which local files would match,
  without changing the database.
- The page shows the result of the last sync.

The real sync:

- Creates missing games and stores their RomM id, so later syncs update the
  same record.
- Stores the external provider ids that RomM already knows: IGDB,
  ScreenScraper, MobyGames, TheGamesDB, LaunchBox, RetroAchievements, Hasheous,
  Steam and Flashpoint. Metadata providers use these ids for an exact lookup
  when switching provider.
- Keeps a **RomM version link** for every ROM. Regional/revision siblings can
  share one Preservarr game while each one keeps its own RomM id and provider
  ids, instead of overwriting the game's id with the last sibling.
- Reuses the RomM description, developer, publisher, genre and release year.
- Looks for each RomM file under the matching Preservarr platform folder and
  links it as a `GameFile` with its CRC/MD5/SHA1 and size.
- If the path does not match, tries the optional **RomM library path** setting,
  then falls back to a local file with the same CRC, and finally to one with
  the same file name.
- Marks games with linked files as **Owned**.
- Never copies or moves ROM files.

The sync is one-way. RomM-only games are kept during later DAT synchronisations
because they carry a `romm_id`. Files whose paths differ between RomM and
Preservarr are not linked until the library layouts match. If RomM's library
root is mounted under a different path, set **RomM library path** in
**Settings → RomM integration** so relative paths can be resolved.

## DAT catalogues

Preservarr can cache verified ROM listings locally (CRC, MD5, SHA1, region,
serial and parent/clone relationships). Only platforms marked as managed are
downloaded.

### Legal sources

- **Libretro Database** (`libretro/libretro-database`, CC BY-SA 4.0 licence): a
  public mirror of the No-Intro and Redump DAT files plus its own converted
  TOSEC DATs. Preservarr reads both the `metadat/` tree and the `dat/` tree,
  which adds systems such as Sinclair ZX81, Enterprise 128, DOS, ScummVM,
  Uzebox, WASM-4, PICO-8, PlayStation Minis, Neo Geo MVS, PC-88 and MSX2+.
  It is the default
  automatic source and is downloaded from `raw.githubusercontent.com`, without
  accounts or scraping.
- **No-Intro DAT-o-MATIC** (<https://datomatic.no-intro.org/>): official source.
  Its **P/C XML** packages include `cloneof`/`romof`. Automatic bulk download is
  not performed in order to respect its terms; you can download the P/C XML and
  run `import_dat` to add it.
- **Redump** (<http://redump.org/dats/>): official DAT files for disc-based
  systems. They can also be imported manually with `import_dat`.
- **TOSEC** (<https://www.tosecdev.org/>): used for systems that No-Intro does
  not cover completely, such as Amstrad CPC and ZX Spectrum. Its format tags
  (`+3`, `48K`, `128K`, `Side A`, `Disk 1`, `[a]`, `[h …]`…) are grouped so the
  catalogue keeps one game per title while any dump format can match it. The
  same shared title/part helpers are used by listings, imports, downloads,
  duplicate cleanup and playlists.
- **Retool clone lists**
  (`unexpectedpanda/retool-clonelists-metadata`, BSD-3-Clause): parent/clone
  regional variant groups that are downloaded alongside the DAT and stored in
  `DatGame.variant_group`. This is the basis for applying 1G1R with region
  priority. Disc and edition tags are kept when matching clone-list titles so
  `(Disc 1)` and `(Disc 2)` never overwrite each other. Explicit `cloneof`
  links in an imported P/C XML take precedence over the clone list; `romof` is
  kept as metadata but is not treated as a variant family because in arcade
  DATs it often points to a shared BIOS.

No ROM is downloaded or distributed: only metadata and hashes.

For ZX Spectrum the automatic source is TOSEC, not No-Intro: No-Intro only
publishes the `+3` disk subset (around 130 entries), while TOSEC covers tape,
16K/48K/128K and `+3` releases. The format and dump markers are removed when
grouping the catalogue, so a single game entry covers all of its formats.

### Cache and updates

The primary DAT is stored in `data/dats/<platform>.dat` with its clone list in
`data/dats/<platform>.clones.json`. Supplemental catalogues use their own
numbered files in the same folder. Each check uses `ETag` and
`If-Modified-Since`, so if the listing has not changed the server responds with
`304` and the file is not downloaded again.

A platform can have a **primary** catalogue plus supplemental catalogues for
digital releases, title updates, DLC, music and video. Initial mappings cover
Xbox 360 (Games on Demand, title updates and digital), Wii U/Wii digital, 3DS
and New 3DS digital, Nintendo DS Download Play, and PSP PSN, PSX2PSP, UMD Music
and UMD Video. All entries are merged into the platform catalogue, so supplemental
games are not pruned when the primary DAT is refreshed.

Adding a platform from the catalogue downloads its DAT automatically. You can
also refresh every managed platform with the **Update DATs** button in the
*Platforms* section; it queues a background task and shows its progress in the
notification panel.

**Platforms → DAT coverage** summarises the DAT source, freshness, entry count
and last check for every managed platform. It also checks the Libretro
repository for DAT files that are not yet mapped to a platform. The same check
is available from the command line:

```bash
python manage.py check_dat_sources
```

DAT updates include the number of games added or removed in their completion
notification.

The DAT is the source of truth for the catalogue: games whose title is no
longer present in the DAT are removed from the database. Their ROM files are
kept, become unmatched and can be relinked by a later scan. The **Reset
catalogue** button rebuilds every managed platform from scratch: it deletes
the game catalogue, downloads the DATs again and scans the library.

Files that cannot be matched (for example known translations that are not in
the official DAT) appear under **Unmatched files**. The eye button marks a
file as ignored without deleting it; ignored files are hidden from the list
and can be reviewed or restored with **Show ignored**.

> A catalogue reset removes game metadata and manual catalogue entries. ROM
> files on disk are never deleted by the reset.

```bash
# check and update managed platforms only
python manage.py sync_dats

# only those that have gone more than PRESERVARR_DAT_SYNC_INTERVAL_HOURS without a check
python manage.py sync_dats --due

# a specific platform, forcing the download
python manage.py sync_dats --platform snes --force

# import an official P/C XML downloaded manually
python manage.py import_dat --platform snes --file "Nintendo - SNES (P/C).xml"

# also import a Retool clone list
python manage.py import_dat --platform psx --file "Sony - PlayStation.dat" \
  --clone-list "Sony - PlayStation (Redump).json"
```

The in-process scheduler queues a DAT update every 24 hours by default,
staggered from the library scan so both do not start at once. Its enabled
state and interval live in **Settings → Scheduled tasks**; the environment
variables only provide the initial values. Outside Docker you can still use
cron if you prefer:

```cron
0 3 * * * cd /path/to/preservarr && .venv/bin/python manage.py sync_dats --due
```

The `DatFile` and `DatGame` models remain available for future 1G1R selection:
it groups by `variant_group`, chooses the preferred region and keeps a single
copy per group.

A manually imported DAT is preserved: `sync_dats` does not overwrite it unless
run with `--force`. This lets you use an official P/C XML with `cloneof`/`romof`
while continuing to update the other platforms automatically.

## REST API

Create an API key from **Settings → API keys**, or from the command line:

```bash
python manage.py create_api_key "My script" --user admin --scope read --expires-days 90
```

New keys default to the least-privileged `read` scope. A key can be
`read`, `write` (read plus changes to games and downloads) or `admin`
(everything, including settings and service credentials). Keys may expire,
are rate limited per key and can be rotated or revoked from Settings or the
Django admin. Rotating keeps the name, scope and expiry but replaces the secret
and clears its usage metadata. The secret is shown only once. Settings also
shows the last use time, client IP and origin/referrer when the client sent
one. Send it only in the `X-Api-Key` header; query-string keys (`?apikey=...`)
are rejected because they leak into logs, history and referrers.

```bash
curl -H "X-Api-Key: YOUR_KEY" http://localhost:8787/api/v1/status/
curl -H "X-Api-Key: YOUR_KEY" http://localhost:8787/api/v1/games/?search=mario
```

Resources available at `/api/v1/`:

`platforms`, `games`, `rootfolders`, `files`, `scans`, `indexers`, `downloadclients`, `downloadqueue`, `history`, `settings`, `apikeys`, `status`.

Interactive API documentation is available at `/api/v1/docs/`, with the raw
OpenAPI schema at `/api/v1/schema/`.

The API supports pagination (`?page=`), search (`?search=`), filters
(`?status=missing`, `?monitored=true`) and ordering (`?ordering=title`). Games
and files can be looked up by hash: `/api/v1/games/?crc=ABCDEF12`,
`?md5=...` or `?sha1=...`; `/api/v1/files/?crc=...` also works. Requests
require a valid API key or a staff session. Safe methods need the `read` scope;
changes need `write`; configuration endpoints such as settings, indexers,
download clients, root folders and API keys require `admin`. Credentials in
settings and download clients are write-only and never returned by the API.

API actions queue the same background jobs as the web interface:

```bash
curl -X POST -H "X-Api-Key: YOUR_KEY" -H "Content-Type: application/json" \
  -d '{"platform": 1, "full": false}' \
  http://localhost:8787/api/v1/actions/scan/

curl -X POST -H "X-Api-Key: YOUR_KEY" -H "Content-Type: application/json" \
  -d '{"path": "/data/import", "dry_run": true}' \
  http://localhost:8787/api/v1/actions/import/
```

These actions create an in-app notification with the `api` category, so they
are also delivered to configured webhooks.

## Static assets

`collectstatic` minifies the application CSS and JavaScript and writes hashed
filenames through Django's manifest staticfiles storage. Nginx can therefore
serve them with long-lived immutable caching while every update gets a new
filename automatically.

## Metadata export

Generate EmulationStation `gamelist.xml` files and RetroArch `.lpl` playlists
for managed platforms:

```bash
# every managed platform, inside each library folder
python manage.py export_metadata

# one platform into an external root
python manage.py export_metadata --platform snes --output /data/exports
```

The command accepts `--format emulationstation`, `--format retroarch` or
`--format both` (default) and copies local covers into the EmulationStation
`images` folder when they are available.

## Tests

Preservarr uses Django's built-in test runner (`manage.py test`); `pytest` is
not required or used by the project.

```bash
python manage.py test
# or
make test

# optional development tooling (adds ruff on top of the runtime requirements)
pip install -r requirements-dev.txt

# optional local checks
python -m ruff check apps preservarr manage.py
python manage.py cleanup_temp --dry-run
python manage.py cleanup_import_history --dry-run

# dependency audit
make audit
# or
python -m pip_audit -r requirements.txt
```

Dependabot checks Python packages, GitHub Actions and the Docker base image
weekly. The **Security** GitHub Actions workflow runs `pip-audit` on pushes,
pull requests and weekly. For an optional container scan, run for example:

```bash
docker scout cves danixu86/preservarr:latest
# or
trivy image danixu86/preservarr:latest
```

To profile SQL queries during development, start the app with
`PRESERVARR_SQL_LOG=1` (or `true`). Django then logs every statement, including
its parameters, to the console. Leave it disabled in normal use because the
log grows quickly.

They cover authentication, the initial administrator, the RomM catalogue,
adding/removing platforms, DAT synchronisation, catalogue game population,
dashboard, settings, platform browsing, poster/table views, search and direct
downloads, qBittorrent and Transmission, the API, library scanning and
verification, notifications, background tasks and title normalisation.

## Roadmap

Natural ideas for continuing the project:

1. **Remote catalogue**: import No-Intro/Redump listings to automatically track which games are missing per platform.

## Notice

Preservarr does not include or distribute ROMs. Use it only with content you have the right to preserve, and respect the laws of your country.
