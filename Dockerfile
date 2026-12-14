FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt ./

# chdman (MAME tools) is used to verify CHD disc images block by block.
# build-essential is only needed while compiling pyppmd/py7zr for CPython and
# is removed in the same layer.
# PostgreSQL client tools are used by the backup and restore feature. Install
# the latest client from the PGDG repository so pg_dump/pg_restore can talk to
# newer PostgreSQL servers than the base distribution ships.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl mame-tools build-essential gettext nginx \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
        -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo $VERSION_CODENAME)-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-17 \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY . .
COPY docker/nginx.conf /etc/nginx/nginx.conf

# collectstatic does not need a runtime secret, but settings now rejects the
# insecure placeholder outside DEBUG. Keep this build-only value out of ENV.
ARG PRESERVARR_BUILD_SECRET_KEY=build-only-collectstatic-secret-0123456789
RUN DJANGO_SECRET_KEY="$PRESERVARR_BUILD_SECRET_KEY" \
    python manage.py collectstatic --noinput

EXPOSE 8787

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["gunicorn", "preservarr.wsgi:application", "--bind", "127.0.0.1:8788", "--workers", "3", "--threads", "16", "--worker-class", "gthread", "--timeout", "120"]
