#!/bin/sh
set -e

python manage.py migrate --noinput

# DAT updates and library scans are handled by the in-process scheduler
# (apps/core/scheduler.py) and can be configured from Settings.

NGINX_PID=""
if [ "${PRESERVARR_NGINX:-true}" = "true" ]; then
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
