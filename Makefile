PYTHON ?= .venv/bin/python

# Pillow 13.1.0 fixes CVE-2026-137940 but is not published yet. Preservarr only
# decodes and converts images and never calls ImageMath, so it cannot trigger
# the affected divide/modulo path. Remove this ignore once 13.1.0 is available.
PIP_AUDIT_IGNORE ?= --ignore-vuln CVE-2026-137940

.PHONY: help install migrate seed superuser run test lint audit check clean-temp scan sync-dats sync-downloads messages compilemessages docker-build docker-up docker-down docker-dev docker-dev-down

help:
	@echo "Preservarr commands"
	@echo "  make install       Create .venv and install dependencies"
	@echo "  make migrate       Apply database migrations"
	@echo "  make seed          Load demo platforms, games and sources"
	@echo "  make superuser     Create an admin user"
	@echo "  make run           Run the development server on :8787"
	@echo "  make test          Run the test suite"
	@echo "  make lint          Check Python code with ruff"
	@echo "  make audit         Audit Python dependencies with pip-audit"
	@echo "  make clean-temp    Remove stale temporary directories in data/"
	@echo "  make scan          Scan all configured root folders"
	@echo "  make sync-dats     Refresh DAT catalogues for managed platforms"
	@echo "  make sync-downloads Poll qBittorrent and import completed downloads"
	@echo "  make docker-build  Build the Docker image"
	@echo "  make docker-up     Build and start the stack with Docker Compose"
	@echo "  make docker-dev    Run the dev server with live code mounted"

install:
	python3 -m venv .venv
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -r requirements.txt

migrate:
	$(PYTHON) manage.py migrate

seed:
	$(PYTHON) manage.py seed_demo

superuser:
	$(PYTHON) manage.py createsuperuser

run:
	$(PYTHON) manage.py runserver 0.0.0.0:8787

test:
	$(PYTHON) manage.py test

lint:
	$(PYTHON) -m ruff check apps preservarr manage.py

audit:
	$(PYTHON) -m pip_audit -r requirements.txt $(PIP_AUDIT_IGNORE)

clean-temp:
	$(PYTHON) manage.py cleanup_temp

check:
	$(PYTHON) manage.py check --deploy

scan:
	$(PYTHON) manage.py scan_library

sync-dats:
	$(PYTHON) manage.py sync_dats

sync-downloads:
	$(PYTHON) manage.py sync_downloads

messages:
	$(PYTHON) manage.py makemessages -l es --no-wrap
	$(PYTHON) manage.py makemessages -d djangojs -l es --no-wrap

compilemessages:
	$(PYTHON) manage.py compilemessages -l es

docker-build:
	docker compose build

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

docker-dev:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build

docker-dev-down:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml down
