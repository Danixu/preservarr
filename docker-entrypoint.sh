#!/bin/sh
set -e

python manage.py migrate --noinput

# DAT updates and library scans are handled by the in-process scheduler
# (apps/core/scheduler.py) and can be configured from Settings.

# Poll qBittorrent and import completed torrents into the library.
if [ "${PRESERVARR_DOWNLOAD_SYNC:-true}" = "true" ]; then
  (
    while true; do
      python manage.py sync_downloads || true
      sleep "${PRESERVARR_DOWNLOAD_SYNC_INTERVAL:-5}"
    done
  ) &
fi

exec "$@"
