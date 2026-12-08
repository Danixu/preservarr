FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN python manage.py collectstatic --noinput

EXPOSE 8787

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["gunicorn", "preservarr.wsgi:application", "--bind", "0.0.0.0:8787", "--workers", "3", "--timeout", "120"]
