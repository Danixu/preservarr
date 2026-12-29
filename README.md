# Preservarr

[![Docker Pulls](https://img.shields.io/docker/pulls/danixu86/preservarr)](https://hub.docker.com/r/danixu86/preservarr)

**Preservarr** is a self-hosted ROM manager and game library built with the same philosophy as the *arr* family: it brings your catalogue, downloads, library and collection status together in one web interface.

It uses DAT files to build a clean, filtered catalogue of your games, imports and organises ROMs in your library, verifies what you have, and helps you find and download what is missing.

See [CHANGELOG.md](CHANGELOG.md) for the version history.

---

## Features

- **Game catalogue from DAT files**: browse every managed platform with its games, artwork and status (owned, missing, downloading or monitored).
- **1G1R hard filter**: keep one preferred release per game using a global or per-platform region priority, with optional version grouping. Excluded regions and revisions are ignored by imports, scans and downloads, so they never appear as unmatched files.
- **Platform catalogue**: 454 platforms supported by RomM are available out of the box. Only the platforms you enable are managed, and each uses its official folder layout.
- **Library scanner and verifier**: index ROMs, check their contents against the DAT, detect missing or invalid files, and keep the library in sync with disk.
- **Smart folder importer**: import mixed folders by CRC, preview what will happen, avoid duplicates, watch an import folder automatically and resume interrupted imports.
- **Automatic and interactive search**: search your indexers for missing or monitored games, pick the best release automatically or choose manually, then send it to your download client.
- **Multiple sources**: Internet Archive direct downloads, MiNERVA, Prowlarr, Torznab, RSS and a configurable HTML scraper.
- **Download clients**: qBittorrent, Transmission and Deluge, with queue tracking, automatic import when downloads finish and retries for transient failures.
- **Covers and metadata**: local cover art from Libretro thumbnails plus metadata from ScreenScraper, IGDB, TheGamesDB, MobyGames or an existing RomM instance.
- **RomM synchronisation**: reuse games, metadata and provider IDs from RomM and link ROM files already present in your library.
- **Arcade / MAME**: versioned MAME catalogues with complete ROM sets, CHDs, samples, set layouts (non-merged, split, merged) and detailed set verification.
- **File tools**: preview and apply DAT-based renaming, clean up duplicates, complete missing parts from owned games and export EmulationStation or RetroArch metadata.
- **Tasks and notifications**: background jobs with progress, resumable checkpoints, in-app notifications, external webhooks and a built-in scheduler.
- **Administration**: users and roles, two-factor authentication and passkeys, read-only mode, backups, health checks, integrity scans, logs, metrics and a versioned REST API.
- **Ready for Docker**: run the published image or Docker Compose and keep everything in a single data folder.

## Quick start

### Docker Compose (recommended)

```bash
cp .env.example .env
# Edit .env and set a long random DJANGO_SECRET_KEY
docker compose up -d
```

Open <http://localhost:8787>. The first start creates an administrator account:

```text
username: admin
password: preservarr
```

Change the default password after signing in. The database, library, covers, backups and logs are stored under `./data`.

If your host user does not have UID/GID `1000`, set `PRESERVARR_UID` and `PRESERVARR_GID` in `.env` and make sure `./data` is writable by that user.

### Published Docker image

```bash
docker pull danixu86/preservarr:latest
```

You can also pull a specific release with `danixu86/preservarr:v0.26.3`.

```bash
docker run -d \
  --name preservarr \
  --restart unless-stopped \
  --user "$(id -u):$(id -g)" \
  -p 8787:8787 \
  -v "$PWD/data:/data" \
  -e PRESERVARR_DATA_DIR=/data \
  -e DJANGO_SECRET_KEY=change-me-to-a-long-random-string \
  -e DJANGO_DEBUG=false \
  -e DJANGO_ALLOWED_HOSTS=preservarr.example.com \
  -e DJANGO_CSRF_TRUSTED_ORIGINS=https://preservarr.example.com \
  danixu86/preservarr:latest
```

Set `DJANGO_ALLOWED_HOSTS` to the hostnames or IPs you use to reach the instance. Behind HTTPS or a reverse proxy, also set `DJANGO_CSRF_TRUSTED_ORIGINS` to the full origin.

### Local development

Preservarr requires Python 3.11 or newer. SQLite is used by default; PostgreSQL is optional.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver 0.0.0.0:8787
```

Open <http://localhost:8787>. Optional demo data can be loaded with `python manage.py seed_demo`.

The included Makefile has shortcuts for the common tasks:

```bash
make install
make migrate
make seed
make run
```

## First steps

1. **Open Settings** and configure the destination library folder, your region priority for 1G1R and your preferred import format, naming rule and language.
2. **Add platforms** from **Platform catalog**. The DAT for each platform is downloaded and processed automatically.
3. **Review the catalogue** in **Games**. Missing and monitored games can be searched; the filters let you focus on what is not yet in your library.
4. **Import or scan your collection**. Use the folder importer for mixed downloads, or run a scan on an existing library folder.
5. **Configure search and downloads** if you want Preservarr to find missing games through indexers and download clients.
6. **Let the scheduler handle maintenance**, or run DAT updates, library scans, backups and health checks manually whenever you prefer.

## Using Preservarr

### Games and platforms

**Platforms → Platform catalog** lists all available platforms. Enable only the systems you want to manage. Each managed platform has its own game catalogue, library folder, ROM extensions, import formats and 1G1R options.

In **Games**, enter a platform to see its catalogue. Games with files are **Owned**, games without files are **Missing**, and monitored games without files are shown as **Monitored**. You can switch between posters and table views, filter by status and enable monitoring per game.

The catalogue comes from the platform DAT. When a DAT is updated, new games appear and games that no longer belong to the catalogue are removed, while ROM files on disk are never deleted.

### 1G1R and version grouping

Preservarr can keep only the best release of each game according to your region priority. Configure the global priority in **Settings**, or override it per platform. The **Enforce 1G1R** option turns the hard filter on or off.

Version grouping can additionally collapse revisions, prototypes, translations and alternate dumps into one catalogue entry, choosing the best build while keeping multi-part releases together.

The filtered catalogue is what the rest of the application uses: folder imports, direct downloads, scans, matching and verification all ignore DAT entries excluded by the active filters.

Changing these options recalculates the stored catalogue automatically. ROM files on disk are never removed when a filter changes.

### Library and scanning

Set the library folder in **Settings**. Each managed platform gets its own subfolder using the official RomM folder name.

Use **Refresh** on a platform to run an incremental scan. New or changed files are verified and linked to games; files that disappeared are removed from the index. Use **Full scan** to re-verify every file, for example after changing a DAT.

The scanner recognises ZIP, 7z, CHD, CSO and ZSO files where the platform supports them, calculates the real contents CRC and marks each file as valid, invalid, unverified or unsupported. Files that do not belong to any DAT entry are listed under **Unmatched files**, where they can be ignored, removed from the index or downloaded/deleted from disk.

### Folder import

The **Importer** accepts a mixed folder and distributes files by CRC to the correct platforms. Use **Preview** first to see which files are ready, duplicated or unmatched.

Before importing, Preservarr checks the active catalogue filters, skips files that already exist and avoids importing another region or revision of a game that is already owned. Multi-disc games are imported together and playlists are generated when needed.

Import modes:

- **Copy**: keep the source and store a new file in the platform format.
- **Move**: move the source into the library.
- **Hardlink**: link the source when possible, falling back to a copy on different filesystems.

The importer can also watch a folder automatically from **Settings**. Import history records each action and supports resuming interrupted jobs.

### Search, indexers and downloads

Configure indexers in **Indexers**:

- **Internet Archive** for direct downloads.
- **MiNERVA** for torrent results.
- **Prowlarr** to import and reuse your existing indexers.
- **Torznab**, **RSS** and a generic **HTML scraper** for additional sources.

Configure **qBittorrent**, **Transmission** or **Deluge** in **Download clients**. When the client and Preservarr see different paths, fill in both **Remote path** and **Preservarr path**. Use **Test connection** to verify the setup.

Use **Interactive search** on a game to browse releases and download one manually, or **Automatic search** to pick the best match. Preservarr checks the release title, platform and expected DAT size, rejects releases for another console and shows active downloads in **Download queue**.

Completed downloads are imported into the platform folder, indexed and linked automatically. Failed items can be retried from the queue.

### Covers and metadata

Covers are downloaded from Libretro thumbnails and stored locally as WebP files inside `data/media/covers/`.

Configure a metadata provider in **Settings** to fetch descriptions, developers, publishers, genres and years from ScreenScraper, IGDB, TheGamesDB, MobyGames or RomM. Use **Update metadata** on a platform to refresh all of its games, or **Update covers** to fill in missing or broken artwork.

### RomM synchronisation

If you already use RomM, configure its URL and API key in **Settings** and use **Sync from RomM**. You can create missing games, update metadata and link local ROM files without copying or moving anything. A dry run shows what would change before applying it.

### DOS

DOS supports three selectable DAT catalogues from the platform settings:

- **Total DOS Collection (TDC)** is the default and has the largest catalogue, including multi-file game archives, documentation and utilities.
- **PureDOS** tracks multi-file DOSZ game packages and its supplemental variant DATs.
- **Libretro** keeps one launchable file per game and has a partial catalogue.

Switching the DOS source queues a catalogue reset and rebuild from the new DAT; game counts can change abruptly, but ROM files on disk are never deleted. Resetting with an unchanged TDC DAT reuses the cached entries, and daily TDC updates only replace added, removed or changed packages.

For TDC, the platform settings also include a **Filter non-game TDC entries** option (enabled by default). It excludes packages tagged as non-games such as cracks, trainers, manuals, documentation, applications, utilities, codes, maps, walkthroughs and guides. Changing it queues a catalogue reset and rebuild so scans, matching and downloads use the filtered catalogue.

### Arcade / MAME

Arcade uses a pinned MAME catalogue with one game per machine and complete ROM sets:

- Choose the MAME version and set layout (**non-merged**, **split** or **merged**) from the platform page.
- Preview a catalogue update before applying it.
- Verify complete ZIP sets, individual CHDs and sample packs.
- Import loose ROMs or partial sets and complete them later.
- Search for missing members or CHD disks of incomplete owned sets.

Switching MAME versions or layouts never deletes files from the library.

### File tools and maintenance

- **Preview renaming** proposes DAT-based names before changing any file.
- **Remove duplicates** previews lower-priority copies and lets you choose what to delete.
- **Complete from owned games** copies missing parts of a set from another owned variant.
- **Integrity** verifies the whole library against the DATs and can quarantine problem files.
- **Export metadata** generates EmulationStation `gamelist.xml` files and RetroArch `.lpl` playlists.
- **Backups** create and restore full-instance archives from the interface or command line.
- **Health** checks disk space, failed jobs, stale DATs, download clients, indexers, metadata providers and database issues.
- **Scheduled tasks** handle DAT updates, library scans, backups, health checks and integrity scans automatically.

### Users and security

The web interface requires authentication. Users can have one of three roles:

- **Administrator**: full access, including settings, users, API keys and maintenance tools.
- **Editor**: manage games, platforms, library, indexers, downloads and imports.
- **Viewer**: read-only access with personal preferences.

Users can enable TOTP two-factor authentication and WebAuthn passkeys from their profile. Administrators can enforce 2FA for administrator accounts, enable read-only maintenance mode and review sign-in and administrative activity in **History**.

### REST API

Create an API key in **Settings → API keys** and send it in the `X-Api-Key` header:

```bash
curl -H "X-Api-Key: YOUR_KEY" http://localhost:8787/api/v1/status/
curl -H "X-Api-Key: YOUR_KEY" http://localhost:8787/api/v1/games/?search=mario
```

The API is available under `/api/v1/`, with interactive documentation at `/api/v1/docs/`. Keys have `read`, `write` or `admin` scopes and can be limited by expiry and rate limit.

## Common commands

```bash
# Scan the library
python manage.py scan_library

# Verify every file in the library
python manage.py scan_library --full

# Update DATs for managed platforms
python manage.py sync_dats

# Import a specific DAT file
python manage.py import_dat --platform snes --file snes.dat

# Update covers or metadata
python manage.py update_covers --platform snes
python manage.py update_metadata --platform snes

# Recalculate the catalogue after changing 1G1R settings
python manage.py apply_one_game_one_rom

# Export EmulationStation / RetroArch metadata
python manage.py export_metadata

# Create a backup
python manage.py backup

# Run health checks or an integrity scan
python manage.py check_health
python manage.py integrity_scan

# Create an API key
python manage.py create_api_key "My script" --user admin --scope read
```

Most commands accept `--help` for their options. Inside Docker Compose, run them with:

```bash
docker compose exec preservarr python manage.py <command>
```

## Configuration

Most options are changed directly in **Settings** in the interface. Environment variables are only needed for deployment details and initial defaults. See [`.env.example`](.env.example) for the complete reference.

The most commonly used variables are:

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required secret key outside development; generate a long random value |
| `DJANGO_DEBUG` | Development mode; keep `false` in production |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames or IPs allowed to access the instance |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Full origins allowed for HTTPS or reverse-proxy access |
| `PRESERVARR_DATA_DIR` | Main data folder (database, library, covers, logs) |
| `PRESERVARR_LIBRARY_PATH` | Optional override for the library folder |
| `PRESERVARR_IMPORT_PATH` | Default import/watch folder |
| `PRESERVARR_UID` / `PRESERVARR_GID` | Container user and group IDs |
| `PRESERVARR_DATABASE_URL` | Optional PostgreSQL connection URL |
| `PRESERVARR_DB_POOL` | Enable the built-in PostgreSQL connection pool (`true` by default) |
| `PRESERVARR_DB_POOL_MIN_SIZE` / `PRESERVARR_DB_POOL_MAX_SIZE` | Per-worker pool size (defaults `1` / `8`) |
| `PRESERVARR_DB_POOL_TIMEOUT` | Seconds to wait for a free pooled connection (default `30`) |
| `PRESERVARR_DB_CONN_MAX_AGE` | Persistent connection age when `PRESERVARR_DB_POOL=false` (`0` closes after each use) |
| `PRESERVARR_SQLITE_CACHE_MB` / `PRESERVARR_SQLITE_MMAP_MB` | SQLite page cache and memory-map size in MiB (defaults `64` / `256`) |
| `PRESERVARR_IMPORT_STALL_SECONDS` / `PRESERVARR_CHD_TIMEOUT` | Folder import stall limit and maximum time for one CHD conversion (defaults `900` / `14400`) |
| `PRESERVARR_DOWNLOAD_HISTORY_DAYS` | Days to retain completed/skipped download queue rows for metrics (default `90`; `0` disables cleanup) |
| `PRESERVARR_ADMIN_USERNAME` / `PRESERVARR_ADMIN_PASSWORD` | Initial administrator credentials |
| `PRESERVARR_TIME_ZONE` / `PRESERVARR_LANGUAGE` | Default time zone and language |
| `PRESERVARR_SCHEDULER` | Enable or disable the built-in scheduler |

Metadata provider credentials and advanced limits are also configured through environment variables or the interface. The full list is documented in `.env.example`.

## Development and tests

```bash
python manage.py test
# or
make test
```

Optional development tools and dependency checks:

```bash
pip install -r requirements-dev.txt
python -m ruff check apps preservarr manage.py
make audit
```

## Legal notice

Preservarr does not include or distribute ROMs. Use it only with content you have the right to preserve, and respect the laws of your country.

Platform icons come from the [RomM](https://github.com/rommapp/romm) project and Libretro/RetroArch. Full attribution is available in [`static/platforms/icons/ATTRIBUTIONS.md`](static/platforms/icons/ATTRIBUTIONS.md).
