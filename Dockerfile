FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp

WORKDIR /app

COPY requirements.txt ./

# chdman (MAME tools) is used to verify CHD disc images block by block.
# build-essential is only needed while compiling pyppmd/py7zr for CPython and
# is removed in the same layer.
# PostgreSQL client tools are used by the backup and restore feature. Install
# PostgreSQL 18 clients from the PGDG repository so pg_dump/pg_restore match
# PostgreSQL 18 servers and can talk to newer servers than the base
# distribution ships.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl mame-tools build-essential gettext nginx \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
        -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo $VERSION_CODENAME)-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-18 \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY . .
COPY docker/nginx.conf /etc/nginx/nginx.conf

# collectstatic does not need a runtime secret; keep the insecure development
# settings only for this build step.
RUN DJANGO_DEBUG=true python manage.py collectstatic --noinput

# Run the application and Nginx without root. The default UID/GID can be
# overridden at build time or with `user:` / PRESERVARR_UID in Compose.
ARG PRESERVARR_UID=1000
ARG PRESERVARR_GID=1000
RUN groupadd --gid "${PRESERVARR_GID}" preservarr \
    && useradd --uid "${PRESERVARR_UID}" --gid preservarr \
        --create-home --home-dir /home/preservarr \
        --shell /usr/sbin/nologin preservarr \
    && install -d -o preservarr -g preservarr -m 0750 /data /app/data \
    && chmod 0755 /app/docker-entrypoint.sh

USER preservarr

EXPOSE 8787

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["gunicorn", "preservarr.wsgi:application", "--bind", "127.0.0.1:8788", "--workers", "3", "--threads", "16", "--worker-class", "gthread", "--timeout", "120"]
