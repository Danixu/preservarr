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

exec "$@"
