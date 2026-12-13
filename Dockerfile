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
RUN apt-get update \
    && apt-get install -y --no-install-recommends mame-tools build-essential gettext nginx \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY . .
COPY docker/nginx.conf /etc/nginx/nginx.conf

RUN python manage.py collectstatic --noinput

EXPOSE 8787

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["gunicorn", "preservarr.wsgi:application", "--bind", "127.0.0.1:8788", "--workers", "3", "--threads", "16", "--worker-class", "gthread", "--timeout", "120"]
