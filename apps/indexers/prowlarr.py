"""Import indexers from a Prowlarr instance into Preservarr."""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request

from django.conf import settings

from apps.core.outbound import open_url as urlopen
from apps.core.outbound import read_limited
from apps.indexers.models import Indexer

USER_AGENT = "Preservarr/1.0 (self-hosted ROM manager)"


class ProwlarrError(Exception):
    """Prowlarr could not be reached or returned invalid data."""


def _request(base_url: str, api_key: str, path: str) -> Request:
    return Request(
        f"{base_url.rstrip('/')}{path}",
        headers={
            "X-Api-Key": api_key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )


def _fetch_indexers(base_url: str, api_key: str) -> list[dict]:
    try:
        with urlopen(
            _request(base_url, api_key, "/api/v1/indexer"),
            timeout=settings.PRESERVARR_INDEXER_TIMEOUT,
        ) as response:
            data = json.loads(read_limited(response).decode("utf-8"))
    except HTTPError as exc:
        if exc.code in {401, 403}:
            raise ProwlarrError(
                "Prowlarr rejected the API key."
            ) from exc
        raise ProwlarrError(
            f"Prowlarr returned HTTP {exc.code}."
        ) from exc
    except (URLError, OSError, ValueError) as exc:
        raise ProwlarrError(str(exc)) from exc
    if not isinstance(data, list):
        raise ProwlarrError("Prowlarr returned an unexpected response.")
    return data


def _categories(remote: dict) -> list[int]:
    capabilities = remote.get("capabilities") or {}
    return [
        int(category["id"])
        for category in capabilities.get("categories", [])
        if category.get("id") is not None
    ]


def import_indexers(base_url: str, api_key: str) -> dict:
    """Create or update one local indexer per Prowlarr indexer."""
    base_url = base_url.strip().rstrip("/")
    api_key = api_key.strip()
    if not base_url or not api_key:
        raise ProwlarrError("Prowlarr URL and API key are required.")

    remote_indexers = _fetch_indexers(base_url, api_key)
    created = 0
    updated = 0
    for remote in remote_indexers:
        name = (remote.get("name") or "").strip()
        if not name:
            continue
        # Preservarr only supports torrent indexers. Prowlarr can front other
        # protocols, but those remote entries are intentionally skipped.
        if (remote.get("protocol") or "torrent") != "torrent":
            continue
        defaults = {
            "protocol": Indexer.Protocol.TORRENT,
            "implementation": Indexer.Implementation.PROWLARR,
            "base_url": base_url,
            "api_key": api_key,
            "prowlarr_indexer_id": remote.get("id"),
            "categories": _categories(remote),
            "enabled": bool(remote.get("enable", True)),
            "priority": int(remote.get("priority") or 25),
        }
        _indexer, was_created = Indexer.objects.update_or_create(
            name=name, defaults=defaults
        )
        if was_created:
            created += 1
        else:
            updated += 1
    return {
        "created": created,
        "updated": updated,
        "total": len(remote_indexers),
    }


def test_connection(base_url: str, api_key: str) -> int:
    return len(_fetch_indexers(base_url, api_key))


__all__ = ["ProwlarrError", "import_indexers", "test_connection"]
