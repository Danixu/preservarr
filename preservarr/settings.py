"""Django settings for Preservarr.

All runtime configuration is read from environment variables so the
application can be deployed with Docker without editing files.
"""

import hashlib
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

from preservarr import __version__

BASE_DIR = Path(__file__).resolve().parent.parent

# Local development: load .env when present (Compose also reads it).
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:  # pragma: no cover - dependency is in requirements
    pass

DATA_DIR = Path(os.environ.get("PRESERVARR_DATA_DIR", BASE_DIR / "data"))


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# --- Core ---------------------------------------------------------------
DEFAULT_SECRET_KEY = "dev-only-insecure-key-change-me-before-deploying"
INSECURE_SECRET_KEYS = {
    DEFAULT_SECRET_KEY,
    "change-me-in-production",
    "change-me-to-a-long-random-string",
}
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", DEFAULT_SECRET_KEY)
DEBUG = env_bool("DJANGO_DEBUG", False)
RUNNING_TESTS = "test" in sys.argv
if (
    not DEBUG
    and (not SECRET_KEY or SECRET_KEY in INSECURE_SECRET_KEYS)
    and not RUNNING_TESTS
):
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY is still set to an insecure placeholder. "
        "Set a long random value for any non-debug installation, or set "
        "DJANGO_DEBUG=true for local development."
    )
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "*" if DEBUG else "")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

PRESERVARR_VERSION = __version__

# Application-wide ScreenScraper developer credentials. Self-hosted users do
# not need them when the build supplies these values.
SCREENSCRAPER_DEVID = os.environ.get("SCREENSCRAPER_DEVID", "")
SCREENSCRAPER_DEVPASSWORD = os.environ.get("SCREENSCRAPER_DEVPASSWORD", "")
SCREENSCRAPER_SOFTNAME = os.environ.get(
    "SCREENSCRAPER_SOFTNAME", "preservarr"
)
# Optional IGDB credentials. They can also be stored from Settings.
IGDB_CLIENT_ID = os.environ.get("IGDB_CLIENT_ID", "")
IGDB_CLIENT_SECRET = os.environ.get("IGDB_CLIENT_SECRET", "")
# Optional TheGamesDB API key. It can also be stored from Settings.
THEGAMESDB_API_KEY = os.environ.get("THEGAMESDB_API_KEY", "")
# Optional MobyGames API key. It can also be stored from Settings.
MOBYGAMES_API_KEY = os.environ.get("MOBYGAMES_API_KEY", "")
PRESERVARR_PORT = int(os.environ.get("PRESERVARR_PORT", "8787"))
PRESERVARR_INDEXER_TIMEOUT = int(os.environ.get("PRESERVARR_INDEXER_TIMEOUT", "20"))
PRESERVARR_QBITTORRENT_TIMEOUT = int(
    os.environ.get("PRESERVARR_QBITTORRENT_TIMEOUT", "20")
)
# Torrent listings and file lists for large torrents can be much larger than
# generic metadata responses, so download-client JSON has its own limit.
PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES = max(
    1024 * 1024,
    int(
        os.environ.get(
            "PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES",
            str(128 * 1024 * 1024),
        )
    ),
)
# The queue is refreshed from qBittorrent through a small local snapshot
# cache. Keep it short so progress stays fresh, but long enough to avoid
# querying qBittorrent from several workers at once.
PRESERVARR_QBITTORRENT_CACHE_SECONDS = int(
    os.environ.get("PRESERVARR_QBITTORRENT_CACHE_SECONDS", "10")
)
# Maximum time a platform batch waits for magnet metadata before leaving the
# remaining items to the periodic download sync.
PRESERVARR_QBITTORRENT_METADATA_TIMEOUT = int(
    os.environ.get("PRESERVARR_QBITTORRENT_METADATA_TIMEOUT", "120")
)
PRESERVARR_DOWNLOAD_TIMEOUT = int(
    os.environ.get("PRESERVARR_DOWNLOAD_TIMEOUT", "1800")
)
PRESERVARR_DOWNLOAD_SYNC = env_bool("PRESERVARR_DOWNLOAD_SYNC", True)
PRESERVARR_WEBHOOK_TIMEOUT = max(
    1, int(os.environ.get("PRESERVARR_WEBHOOK_TIMEOUT", "10"))
)
PRESERVARR_WEBHOOK_INTERVAL = max(
    1, int(os.environ.get("PRESERVARR_WEBHOOK_INTERVAL", "5"))
)
PRESERVARR_DOWNLOAD_SYNC_ACTIVE_INTERVAL = max(
    1,
    int(
        os.environ.get(
            "PRESERVARR_DOWNLOAD_SYNC_ACTIVE_INTERVAL",
            os.environ.get("PRESERVARR_DOWNLOAD_SYNC_INTERVAL", "10"),
        )
    ),
)
PRESERVARR_DOWNLOAD_SYNC_IDLE_INTERVAL = max(
    PRESERVARR_DOWNLOAD_SYNC_ACTIVE_INTERVAL,
    int(os.environ.get("PRESERVARR_DOWNLOAD_SYNC_IDLE_INTERVAL", "60")),
)
# Backwards-compatible alias for code that only needs the active interval.
PRESERVARR_DOWNLOAD_SYNC_INTERVAL = PRESERVARR_DOWNLOAD_SYNC_ACTIVE_INTERVAL
PRESERVARR_LIBRARY_PATH = os.environ.get("PRESERVARR_LIBRARY_PATH", "")
PRESERVARR_IMPORT_PATH = os.environ.get(
    "PRESERVARR_IMPORT_PATH", str(DATA_DIR / "import")
)
PRESERVARR_MAX_IMPORT_BYTES = max(
    0,
    int(
        os.environ.get(
            "PRESERVARR_MAX_IMPORT_BYTES", str(64 * 1024 * 1024 * 1024)
        )
    ),
)
PRESERVARR_MAX_ARCHIVE_MEMBERS = max(
    1, int(os.environ.get("PRESERVARR_MAX_ARCHIVE_MEMBERS", "5000"))
)

# SQLite is fine for a self-hosted instance, but concurrent writers (web
# requests plus background jobs) need a longer busy timeout.  WAL lets readers
# keep working while a writer holds the lock, and IMMEDIATE transactions avoid
# the lock-upgrade deadlock that produces most "database is locked" errors.
PRESERVARR_SQLITE_TIMEOUT = int(os.environ.get("PRESERVARR_SQLITE_TIMEOUT", "30"))
# Checkpoint after this many WAL pages (about 4 MiB with the default page
# size) and truncate the WAL back to this byte limit once checkpointed.
PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT = max(
    100,
    int(os.environ.get("PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT", "1000")),
)
PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB = max(
    1,
    int(os.environ.get("PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB", "64")),
)
# Larger SQLite page caches and read-only memory mapping keep random B-tree
# updates from large DAT imports (such as TDC) from thrashing the disk.
PRESERVARR_SQLITE_CACHE_MB = max(
    1, int(os.environ.get("PRESERVARR_SQLITE_CACHE_MB", "64"))
)
PRESERVARR_SQLITE_MMAP_MB = max(
    0, int(os.environ.get("PRESERVARR_SQLITE_MMAP_MB", "256"))
)
# Weekly SQLite ANALYZE refreshes the query planner statistics when no
# background jobs are active.
PRESERVARR_SQLITE_ANALYZE = env_bool("PRESERVARR_SQLITE_ANALYZE", True)
PRESERVARR_TEMP_CLEANUP = env_bool("PRESERVARR_TEMP_CLEANUP", True)
PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS = max(
    1,
    int(os.environ.get("PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS", "168")),
)

# Bootstrap administrator created after migrations on an empty database.
PRESERVARR_ADMIN_USERNAME = os.environ.get("PRESERVARR_ADMIN_USERNAME", "admin")
PRESERVARR_ADMIN_PASSWORD = os.environ.get("PRESERVARR_ADMIN_PASSWORD", "preservarr")
PRESERVARR_ADMIN_EMAIL = os.environ.get("PRESERVARR_ADMIN_EMAIL", "admin@localhost")

# Cover art lookup (Libretro thumbnails). Disable for fully offline instances.
PRESERVARR_FETCH_COVERS = env_bool("PRESERVARR_FETCH_COVERS", True)
PRESERVARR_VALIDATE_COVERS = env_bool("PRESERVARR_VALIDATE_COVERS", True)
PRESERVARR_COVER_TIMEOUT = int(os.environ.get("PRESERVARR_COVER_TIMEOUT", "10"))
PRESERVARR_MAX_COVER_BYTES = max(
    1024 * 1024,
    int(
        os.environ.get(
            "PRESERVARR_MAX_COVER_BYTES", str(10 * 1024 * 1024)
        )
    ),
)
PRESERVARR_MAX_COVER_PIXELS = max(
    10_000, int(os.environ.get("PRESERVARR_MAX_COVER_PIXELS", "25000000"))
)

# ROM catalogue (DAT) synchronisation. Only managed platforms are fetched.
PRESERVARR_LIBRARY_SCAN = env_bool("PRESERVARR_LIBRARY_SCAN", True)
PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS = int(
    os.environ.get("PRESERVARR_LIBRARY_SCAN_INTERVAL_HOURS", "24")
)
PRESERVARR_SCAN_HISTORY_DAYS = int(
    os.environ.get("PRESERVARR_SCAN_HISTORY_DAYS", "30")
)
PRESERVARR_IMPORT_HISTORY_DAYS = max(
    0, int(os.environ.get("PRESERVARR_IMPORT_HISTORY_DAYS", "90"))
)
PRESERVARR_DOWNLOAD_HISTORY_DAYS = max(
    0, int(os.environ.get("PRESERVARR_DOWNLOAD_HISTORY_DAYS", "90"))
)
PRESERVARR_DOWNLOAD_HISTORY_CLEANUP = env_bool(
    "PRESERVARR_DOWNLOAD_HISTORY_CLEANUP", True
)
# Outbound HTTP requests validate scheme, host and port. Private/LAN targets
# are allowed by default for self-hosted services; enable strict mode to block
# loopback, private, link-local and reserved addresses.
PRESERVARR_STRICT_OUTBOUND_URLS = env_bool(
    "PRESERVARR_STRICT_OUTBOUND_URLS", False
)
PRESERVARR_HTTP_TIMEOUT = max(
    1, int(os.environ.get("PRESERVARR_HTTP_TIMEOUT", "30"))
)
PRESERVARR_MAX_RESPONSE_BYTES = max(
    1024 * 1024,
    int(os.environ.get("PRESERVARR_MAX_RESPONSE_BYTES", str(16 * 1024 * 1024))),
)
PRESERVARR_MAX_DOWNLOAD_BYTES = max(
    0,
    int(
        os.environ.get(
            "PRESERVARR_MAX_DOWNLOAD_BYTES", str(64 * 1024 * 1024 * 1024)
        )
    ),
)
PRESERVARR_WORKERS = max(
    1, int(os.environ.get("PRESERVARR_WORKERS", "5"))
)
# IO-heavy jobs (scans, imports, downloads, DAT updates, backups) are kept
# below this limit so they cannot occupy every queue worker and starve quick
# tasks such as cover or metadata updates.
PRESERVARR_HEAVY_WORKERS = max(
    0, int(os.environ.get("PRESERVARR_HEAVY_WORKERS", "1"))
)
PRESERVARR_SEARCH_WORKERS = max(
    1, int(os.environ.get("PRESERVARR_SEARCH_WORKERS", "4"))
)
PRESERVARR_WORKER_HEARTBEAT_SECONDS = max(
    5, int(os.environ.get("PRESERVARR_WORKER_HEARTBEAT_SECONDS", "30"))
)
# Jobs queued or running longer than these limits are closed as timed out so
# they do not block the queue forever. Folder imports process whole ROM
# collections, so they get a longer, configurable limit.
PRESERVARR_STALE_JOB_HOURS = max(
    1, int(os.environ.get("PRESERVARR_STALE_JOB_HOURS", "6"))
)
PRESERVARR_IMPORT_TIMEOUT_HOURS = max(
    1, int(os.environ.get("PRESERVARR_IMPORT_TIMEOUT_HOURS", "24"))
)
PRESERVARR_IMPORT_STALL_SECONDS = max(
    1, int(os.environ.get("PRESERVARR_IMPORT_STALL_SECONDS", "900"))
)
# CHD creation/extraction can take hours for large DVD images on slow CPUs.
# This limit is independent of the shorter per-block verification timeout.
PRESERVARR_CHD_TIMEOUT = max(
    60, int(os.environ.get("PRESERVARR_CHD_TIMEOUT", "14400"))
)
PRESERVARR_DAT_SYNC = env_bool("PRESERVARR_DAT_SYNC", True)
PRESERVARR_DAT_SYNC_INTERVAL_HOURS = int(
    os.environ.get("PRESERVARR_DAT_SYNC_INTERVAL_HOURS", "24")
)
PRESERVARR_DAT_TIMEOUT = int(os.environ.get("PRESERVARR_DAT_TIMEOUT", "60"))

# Full-instance backups. Database dumps use the native format of the
# configured engine (SQLite backup API or PostgreSQL pg_dump), so the same
# archive can be restored without changing the database backend.
PRESERVARR_BACKUP_DIR = Path(
    os.environ.get("PRESERVARR_BACKUP_DIR", DATA_DIR / "backups")
)
PRESERVARR_BACKUP_SCHEDULE = env_bool("PRESERVARR_BACKUP_SCHEDULE", True)
PRESERVARR_BACKUP_INTERVAL_HOURS = max(
    1, int(os.environ.get("PRESERVARR_BACKUP_INTERVAL_HOURS", "24"))
)
PRESERVARR_BACKUP_RETENTION = max(
    1, int(os.environ.get("PRESERVARR_BACKUP_RETENTION", "7"))
)
PRESERVARR_BACKUP_TIMEOUT = max(
    60, int(os.environ.get("PRESERVARR_BACKUP_TIMEOUT", "3600"))
)
PRESERVARR_MAX_BACKUP_UPLOAD_BYTES = max(
    1024 * 1024,
    int(
        os.environ.get(
            "PRESERVARR_MAX_BACKUP_UPLOAD_BYTES", str(2 * 1024**3)
        )
    ),
)
PRESERVARR_BACKUP_INCLUDE_MEDIA = env_bool(
    "PRESERVARR_BACKUP_INCLUDE_MEDIA", True
)
PRESERVARR_BACKUP_INCLUDE_DATS = env_bool(
    "PRESERVARR_BACKUP_INCLUDE_DATS", True
)

# Health checks and alerts. The scheduled task runs every hour by default and
# only sends notifications when a check changes state (with optional repeats).
PRESERVARR_HEALTH_ENABLED = env_bool("PRESERVARR_HEALTH_ENABLED", True)
PRESERVARR_HEALTH_SCHEDULE = env_bool("PRESERVARR_HEALTH_SCHEDULE", True)
PRESERVARR_HEALTH_INTERVAL_HOURS = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_INTERVAL_HOURS", "1"))
)
PRESERVARR_HEALTH_REPEAT_HOURS = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_REPEAT_HOURS", "24"))
)
PRESERVARR_HEALTH_DISK_PERCENT = float(
    os.environ.get("PRESERVARR_HEALTH_DISK_PERCENT", "10")
)
PRESERVARR_HEALTH_DISK_GB = float(
    os.environ.get("PRESERVARR_HEALTH_DISK_GB", "5")
)
PRESERVARR_HEALTH_JOB_FAILURES = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_JOB_FAILURES", "3"))
)
PRESERVARR_HEALTH_JOB_WINDOW_HOURS = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_JOB_WINDOW_HOURS", "24"))
)
PRESERVARR_HEALTH_DAT_STALE_DAYS = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_DAT_STALE_DAYS", "14"))
)
PRESERVARR_HEALTH_TIMEOUT = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_TIMEOUT", "10"))
)
PRESERVARR_HEALTH_DB_SLOW_MS = max(
    100, int(os.environ.get("PRESERVARR_HEALTH_DB_SLOW_MS", "2000"))
)
PRESERVARR_HEALTH_DB_LOCK_WINDOW_HOURS = max(
    1, int(os.environ.get("PRESERVARR_HEALTH_DB_LOCK_WINDOW_HOURS", "24"))
)

# Historical metrics. A daily snapshot is stored in the database and rendered
# in the Metrics page. The Prometheus endpoint is disabled by default and can
# optionally require a bearer token.
PRESERVARR_METRICS_SNAPSHOT = env_bool("PRESERVARR_METRICS_SNAPSHOT", True)
PRESERVARR_METRICS_INTERVAL_HOURS = max(
    1, int(os.environ.get("PRESERVARR_METRICS_INTERVAL_HOURS", "24"))
)
PRESERVARR_METRICS_RETENTION_DAYS = max(
    30, int(os.environ.get("PRESERVARR_METRICS_RETENTION_DAYS", "730"))
)
PRESERVARR_PROMETHEUS_ENABLED = env_bool(
    "PRESERVARR_PROMETHEUS_ENABLED", False
)
PRESERVARR_PROMETHEUS_TOKEN = os.environ.get(
    "PRESERVARR_PROMETHEUS_TOKEN", ""
)

# Library integrity. A full verification reads every file and can take many
# hours, so the monthly task is opt-in. Manual runs are always available.
PRESERVARR_INTEGRITY_SCHEDULE = env_bool(
    "PRESERVARR_INTEGRITY_SCHEDULE", True
)
PRESERVARR_INTEGRITY_INTERVAL_HOURS = max(
    24, int(os.environ.get("PRESERVARR_INTEGRITY_INTERVAL_HOURS", "720"))
)
PRESERVARR_INTEGRITY_QUARANTINE_DIR = Path(
    os.environ.get(
        "PRESERVARR_INTEGRITY_QUARANTINE_DIR",
        DATA_DIR / "quarantine",
    )
)
PRESERVARR_INTEGRITY_CHECKPOINT_INTERVAL = max(
    1, int(os.environ.get("PRESERVARR_INTEGRITY_CHECKPOINT_INTERVAL", "100"))
)

# Watch-folder importer. The folder itself is configured in Settings.
PRESERVARR_WATCH_INTERVAL = max(
    10, int(os.environ.get("PRESERVARR_WATCH_INTERVAL", "60"))
)
PRESERVARR_API_THROTTLE_RATE = os.environ.get(
    "PRESERVARR_API_THROTTLE_RATE", "240/min"
)

# --- Applications -------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    # Local
    "apps.core",
    "apps.platforms",
    "apps.games",
    "apps.dats",
    "apps.library",
    "apps.indexers",
    "apps.downloadclients",
    "apps.history",
    "apps.api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.AppSettingCacheMiddleware",
    "apps.core.middleware.CurrentUserMiddleware",
    "apps.core.middleware.LanguagePreferenceMiddleware",
    "apps.core.middleware.PreservarrLoginRequiredMiddleware",
    "apps.core.middleware.RoleAccessMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "preservarr.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "preservarr.context_processors.preservarr",
            ],
        },
    },
]

WSGI_APPLICATION = "preservarr.wsgi.application"
ASGI_APPLICATION = "preservarr.asgi.application"

# --- Cache --------------------------------------------------------------
# Shared by the web workers and the sync_downloads command so the torrent
# snapshot survives between processes. The default lives in the system temp
# folder because the mounted data directory may be read-only for the local
# user in development (Docker writes it as root).
_CACHE_DIR = os.environ.get("PRESERVARR_CACHE_DIR")
if not _CACHE_DIR:
    _data_tag = hashlib.sha1(str(DATA_DIR).encode()).hexdigest()[:12]
    _CACHE_DIR = str(
        Path(tempfile.gettempdir()) / f"preservarr-cache-{_data_tag}"
    )
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": _CACHE_DIR,
    },
    "catalogue": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": str(Path(_CACHE_DIR) / "catalogue"),
    },
    "live": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": str(Path(_CACHE_DIR) / "live"),
    },
}
if "test" in sys.argv:
    # Tests roll the database back between cases; the derived catalogue and
    # live snapshot caches would otherwise leak data from one test into the
    # next. The general cache stays enabled because download polling tests
    # exercise it.
    CACHES["catalogue"] = {
        "BACKEND": "django.core.cache.backends.dummy.DummyCache",
    }
    CACHES["live"] = {
        "BACKEND": "django.core.cache.backends.dummy.DummyCache",
    }

# --- Database -----------------------------------------------------------
DATA_DIR.mkdir(parents=True, exist_ok=True)

def _database_config() -> dict:
    """Build the Django database config from SQLite defaults or a URL."""
    database_url = os.environ.get("PRESERVARR_DATABASE_URL", "").strip()
    if not database_url:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get(
                "PRESERVARR_DB_PATH", DATA_DIR / "db.sqlite3"
            ),
            "OPTIONS": {
                # Seconds a connection waits for a lock before raising
                # "database is locked".
                "timeout": PRESERVARR_SQLITE_TIMEOUT,
                # Serialise writers at BEGIN so they wait instead of
                # deadlocking while upgrading a deferred read transaction.
                "transaction_mode": "IMMEDIATE",
                "init_command": (
                    "PRAGMA journal_mode=WAL;"
                    "PRAGMA synchronous=NORMAL;"
                    f"PRAGMA busy_timeout={PRESERVARR_SQLITE_TIMEOUT * 1000};"
                    f"PRAGMA wal_autocheckpoint={PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT};"
                    "PRAGMA journal_size_limit="
                    f"{PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB * 1024 * 1024};"
                    f"PRAGMA cache_size=-{PRESERVARR_SQLITE_CACHE_MB * 1024};"
                    f"PRAGMA mmap_size={PRESERVARR_SQLITE_MMAP_MB * 1024 * 1024};"
                    "PRAGMA temp_store=MEMORY"
                ),
            },
        }

    parsed = urlparse(database_url)
    schemes = {
        "postgres": "django.db.backends.postgresql",
        "postgresql": "django.db.backends.postgresql",
        "pgsql": "django.db.backends.postgresql",
    }
    engine = schemes.get(parsed.scheme.lower())
    if engine is None:
        raise ValueError(
            "PRESERVARR_DATABASE_URL must use the postgres:// or "
            "postgresql:// scheme."
        )
    options = {
        key: value for key, value in parse_qsl(parsed.query, keep_blank_values=True)
    }
    # A URL query string cannot reliably carry a nested Django pool config,
    # so pooling is controlled with the PRESERVARR_DB_POOL* variables.
    options.pop("pool", None)
    if env_bool("PRESERVARR_DB_POOL", True):
        min_size = max(
            0, int(os.environ.get("PRESERVARR_DB_POOL_MIN_SIZE", "1"))
        )
        max_size = max(
            min_size,
            int(os.environ.get("PRESERVARR_DB_POOL_MAX_SIZE", "8")),
        )
        timeout = max(
            0.1,
            float(os.environ.get("PRESERVARR_DB_POOL_TIMEOUT", "30")),
        )
        max_idle = max(
            0.0,
            float(os.environ.get("PRESERVARR_DB_POOL_MAX_IDLE", "300")),
        )
        max_lifetime = max(
            0.0,
            float(os.environ.get("PRESERVARR_DB_POOL_MAX_LIFETIME", "3600")),
        )
        options["pool"] = {
            "min_size": min_size,
            "max_size": max_size,
            "timeout": timeout,
            "max_idle": max_idle,
            "max_lifetime": max_lifetime,
        }
        # Django's PostgreSQL pool requires non-persistent connections.
        conn_max_age = 0
    else:
        conn_max_age = int(
            os.environ.get("PRESERVARR_DB_CONN_MAX_AGE", "0")
        )
    return {
        "ENGINE": engine,
        "NAME": unquote(parsed.path.lstrip("/")),
        "USER": unquote(parsed.username or ""),
        "PASSWORD": unquote(parsed.password or ""),
        "HOST": parsed.hostname or "",
        "PORT": str(parsed.port or ""),
        "OPTIONS": options,
        "CONN_MAX_AGE": conn_max_age,
    }


DATABASES = {"default": _database_config()}

# --- Authentication -----------------------------------------------------
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

# --- Email (password resets and optional notifications) -----------------
EMAIL_BACKEND = os.environ.get(
    "DJANGO_EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = os.environ.get("DJANGO_EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("DJANGO_EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.environ.get("DJANGO_EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("DJANGO_EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("DJANGO_EMAIL_USE_SSL", False)
DEFAULT_FROM_EMAIL = os.environ.get(
    "DJANGO_DEFAULT_FROM_EMAIL", "preservarr@localhost"
)
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# --- Passwords ----------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.core.password_policy.ConfiguredPasswordValidator"},
]

# Login throttling. Uses the configured cache backend.
PRESERVARR_LOGIN_MAX_ATTEMPTS = max(
    1, int(os.environ.get("PRESERVARR_LOGIN_MAX_ATTEMPTS", "5"))
)
PRESERVARR_LOGIN_WINDOW_SECONDS = max(
    30, int(os.environ.get("PRESERVARR_LOGIN_WINDOW_SECONDS", "300"))
)
PRESERVARR_2FA_MAX_ATTEMPTS = max(
    1, int(os.environ.get("PRESERVARR_2FA_MAX_ATTEMPTS", "5"))
)
PRESERVARR_2FA_WINDOW_SECONDS = max(
    30, int(os.environ.get("PRESERVARR_2FA_WINDOW_SECONDS", "300"))
)
PRESERVARR_WEBAUTHN_RP_ID = os.environ.get(
    "PRESERVARR_WEBAUTHN_RP_ID", ""
)
PRESERVARR_WEBAUTHN_RP_NAME = os.environ.get(
    "PRESERVARR_WEBAUTHN_RP_NAME", "Preservarr"
)

# --- I18N ---------------------------------------------------------------
LANGUAGE_CODE = os.environ.get("PRESERVARR_LANGUAGE", "en-us")
LANGUAGES = [
    ("en", "English"),
    ("es", "Español"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = os.environ.get("PRESERVARR_TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

# --- Static & media -----------------------------------------------------
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = DATA_DIR / "media"

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "apps.core.storage.MinifyingManifestStaticFilesStorage",
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Django REST Framework ---------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.core.authentication.ApiKeyAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "apps.core.permissions.HasApiKeyOrStaff",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.core.throttling.ApiKeyRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "api": PRESERVARR_API_THROTTLE_RATE,
    },
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_VERSIONING_CLASS": "rest_framework.versioning.URLPathVersioning",
    "DEFAULT_VERSION": "v1",
    "ALLOWED_VERSIONS": ["v1"],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Preservarr API",
    "DESCRIPTION": (
        "Read and manage the Preservarr library. Authenticate with the "
        "X-Api-Key header."
    ),
    "VERSION": PRESERVARR_VERSION,
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# --- Security -----------------------------------------------------------
# Safe defaults for every deployment. HTTPS-only cookies and HSTS are opt-in
# because most home instances start behind a plain HTTP reverse proxy.
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
PRESERVARR_SESSION_AGE_HOURS = max(
    1, int(os.environ.get("PRESERVARR_SESSION_AGE_HOURS", "336"))
)
SESSION_COOKIE_AGE = PRESERVARR_SESSION_AGE_HOURS * 3600
SESSION_COOKIE_HTTPONLY = True
# Report-only by default so an existing customisation cannot break. Set
# PRESERVARR_CSP_REPORT_ONLY=false to enforce the policy.
PRESERVARR_CSP_REPORT_ONLY = env_bool("PRESERVARR_CSP_REPORT_ONLY", True)
PRESERVARR_PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
    "browsing-topics=()"
)
PRESERVARR_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "img-src 'self' data: https:; "
    "font-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "worker-src 'self'"
)
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
PRESERVARR_HTTPS = env_bool("PRESERVARR_HTTPS", False)
if PRESERVARR_HTTPS:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool("PRESERVARR_SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(
        os.environ.get("PRESERVARR_HSTS_SECONDS", "31536000")
    )
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Logging ------------------------------------------------------------
LOG_LEVEL = os.environ.get("PRESERVARR_LOG_LEVEL", "INFO").upper()
LOGS_DIR = DATA_DIR / "logs"
try:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    probe = LOGS_DIR / ".write-test"
    probe.write_text("", encoding="utf-8")
    probe.unlink(missing_ok=True)
except OSError:
    # Local development may use a data directory owned by root. Keep the app
    # usable and put logs in a writable temporary directory instead.
    LOGS_DIR = Path(tempfile.gettempdir()) / f"preservarr-logs-{_data_tag}"
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "preservarr.log"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "[{asctime}] {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(LOG_FILE),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 3,
            "encoding": "utf-8",
            "formatter": "simple",
        },
    },
    "root": {"handlers": ["console", "file"], "level": LOG_LEVEL},
    "loggers": {
        "django.request": {
            "handlers": ["console", "file"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}
# Opt-in SQL profiling for development. Django logs every statement through
# ``django.db.backends`` at DEBUG level; leave this off in normal use.
PRESERVARR_SQL_LOG = env_bool("PRESERVARR_SQL_LOG", False)
if PRESERVARR_SQL_LOG:
    LOGGING["loggers"]["django.db.backends"] = {
        "handlers": ["console"],
        "level": "DEBUG",
        "propagate": False,
    }
