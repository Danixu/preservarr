#!/bin/sh
set -e

python manage.py migrate --noinput

# Optional daily DAT catalogue refresh. The command uses ETag/Last-Modified,
# so unchanged catalogues cost almost nothing.
if [ "${PRESERVARR_DAT_SYNC:-false}" = "true" ]; then
  (
    while true; do
      python manage.py sync_dats --due || true
      sleep 3600
    done
  ) &
fi

# Daily library scan: keeps indexed files in sync with the disk.
if [ "${PRESERVARR_LIBRARY_SCAN:-true}" = "true" ]; then
  (
    while true; do
      python manage.py scan_library --due || true
      sleep 3600
    done
  ) &
fi

# Poll qBittorrent and import completed torrents into the library.
if [ "${PRESERVARR_DOWNLOAD_SYNC:-true}" = "true" ]; then
  (
    while true; do
      python manage.py sync_downloads || true
      sleep "${PRESERVARR_DOWNLOAD_SYNC_INTERVAL:-60}"
    done
  ) &
fi

exec "$@"
