#!/bin/sh
set -e

# New files created by the app stay private to the container user/group.
umask 027

DATA_DIR="${PRESERVARR_DATA_DIR:-/app/data}"
if [ ! -d "$DATA_DIR" ]; then
  if ! mkdir -p "$DATA_DIR"; then
    echo "ERROR: cannot create data directory $DATA_DIR" >&2
    exit 1
  fi
fi
if [ ! -w "$DATA_DIR" ]; then
  echo "ERROR: data directory $DATA_DIR is not writable by uid $(id -u), gid $(id -g)." >&2
  echo "Fix its ownership on the host, or set PRESERVARR_UID/PRESERVARR_GID to match it." >&2
  exit 1
fi
# Tighten the top-level data directory; the umask above covers new content.
chmod 750 "$DATA_DIR" 2>/dev/null || true

python manage.py migrate --noinput

# DAT updates and library scans are handled by the in-process scheduler
# (apps/core/scheduler.py) and can be configured from Settings.

NGINX_PID=""
if [ "${PRESERVARR_NGINX:-true}" = "true" ]; then
  mkdir -p /tmp/nginx
  nginx -c /etc/nginx/nginx.conf -g "daemon off;" &
  NGINX_PID=$!
fi

"$@" &
APP_PID=$!

shutdown() {
  trap - TERM INT
  set +e

  kill -TERM "$APP_PID" 2>/dev/null
  [ -n "$NGINX_PID" ] && kill -TERM "$NGINX_PID" 2>/dev/null
  wait "$APP_PID" 2>/dev/null
  [ -n "$NGINX_PID" ] && wait "$NGINX_PID" 2>/dev/null
  exit 0
}

trap shutdown TERM INT

# Keep both processes alive; if either exits, stop the other cleanly.
if [ -n "$NGINX_PID" ]; then
  while kill -0 "$APP_PID" 2>/dev/null && kill -0 "$NGINX_PID" 2>/dev/null; do
    sleep 1
  done
else
  while kill -0 "$APP_PID" 2>/dev/null; do
    sleep 1
  done
fi

shutdown
