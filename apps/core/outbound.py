"""Validation and bounded opening of outbound HTTP(S) URLs.

Self-hosted instances routinely talk to services on the local network such as
Prowlarr, qBittorrent, RomM or a reverse proxy (``http://gluetun:8888``). Those
targets are allowed by default. Set ``PRESERVARR_STRICT_OUTBOUND_URLS=true`` to
also reject hostnames that resolve to private, loopback, link-local or reserved
addresses.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)

from django.conf import settings

_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class UnsafeURLError(URLError):
    """The URL is malformed or blocked by the strict outbound policy."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


class ResponseTooLargeError(UnsafeURLError):
    """The remote response exceeds the configured size limit."""


def _strict_enabled(strict: bool | None) -> bool:
    if strict is not None:
        return strict
    return bool(getattr(settings, "PRESERVARR_STRICT_OUTBOUND_URLS", False))


def _address_blocked(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not address.is_global


def _validate_strict_target(hostname: str, port: int) -> None:
    lowered = hostname.casefold().rstrip(".")
    if lowered == "localhost" or lowered.endswith(".localhost"):
        raise UnsafeURLError(
            "Outbound URL points to a local address and is blocked by "
            "PRESERVARR_STRICT_OUTBOUND_URLS."
        )
    try:
        infos = socket.getaddrinfo(
            hostname, port, type=socket.SOCK_STREAM
        )
    except OSError:
        # If DNS cannot resolve the host now the connection will fail anyway.
        # Validation runs again before every request, so a later resolution
        # to a blocked address is still rejected.
        return
    for info in infos:
        address = str(info[4][0])
        if _address_blocked(address):
            raise UnsafeURLError(
                "Outbound URL resolves to a private or reserved address "
                f"({address}) and is blocked by PRESERVARR_STRICT_OUTBOUND_URLS."
            )


def validate_outbound_url(
    value: str,
    *,
    strict: bool | None = None,
    allow_magnet: bool = False,
    max_length: int = 4096,
) -> str:
    """Validate an outbound URL and return it without surrounding spaces."""
    if not isinstance(value, str):
        raise UnsafeURLError("Enter a valid URL.")
    value = value.strip()
    if not value:
        raise UnsafeURLError("Enter a valid URL.")
    if len(value) > max_length:
        raise UnsafeURLError(
            f"The URL is longer than {max_length} characters."
        )
    if any(character.isspace() or ord(character) < 32 for character in value):
        raise UnsafeURLError("The URL contains invalid whitespace or characters.")
    if allow_magnet and value.casefold().startswith("magnet:"):
        if not value[len("magnet:") :].startswith("?"):
            raise UnsafeURLError("Enter a valid magnet link.")
        return value
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise UnsafeURLError("Enter a valid URL.") from exc
    scheme = parsed.scheme.casefold()
    if scheme not in {"http", "https"}:
        raise UnsafeURLError("Only http:// and https:// URLs are allowed.")
    if not parsed.netloc or not parsed.hostname:
        raise UnsafeURLError(
            "Enter a full URL including the scheme and host."
        )
    if "\\" in parsed.netloc:
        raise UnsafeURLError("The URL host is not valid.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeURLError("The URL port is not valid.") from exc
    if port is not None and port <= 0:
        raise UnsafeURLError("The URL port is not valid.")
    if _strict_enabled(strict):
        _validate_strict_target(
            parsed.hostname,
            port or (443 if scheme == "https" else 80),
        )
    return value


def validate_host(value: str, *, max_length: int = 255) -> str:
    """Validate a download-client hostname or IP without scheme or path."""
    value = (value or "").strip()
    if not value:
        raise UnsafeURLError("Enter a host name or IP address.")
    if len(value) > max_length:
        raise UnsafeURLError(
            f"The host is longer than {max_length} characters."
        )
    if any(character.isspace() for character in value):
        raise UnsafeURLError("The host cannot contain spaces.")
    if "://" in value or "/" in value or "\\" in value or "@" in value:
        raise UnsafeURLError(
            "Enter only the host name or IP address, without a scheme or path."
        )
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1]
        try:
            ipaddress.IPv6Address(inner)
        except ValueError as exc:
            raise UnsafeURLError("Enter a valid IPv6 address.") from exc
        return value
    if ":" in value:
        try:
            ipaddress.IPv6Address(value)
        except ValueError as exc:
            raise UnsafeURLError(
                "Enter only the host name or IP address; use the port field "
                "for the port."
            ) from exc
        return f"[{value}]"
    if not _HOST_RE.match(value):
        raise UnsafeURLError("Enter a valid host name or IP address.")
    return value


def read_limited(response, max_bytes: int | None = None) -> bytes:
    """Read a response body, failing if it exceeds ``max_bytes``."""
    if max_bytes is None:
        max_bytes = int(
            getattr(settings, "PRESERVARR_MAX_RESPONSE_BYTES", 16 * 1024 * 1024)
        )
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            declared = int(headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            declared = 0
        if declared > max_bytes:
            raise ResponseTooLargeError(
                f"Response exceeds the {max_bytes} byte limit."
            )
    reader = response.read
    chunk_size = min(64 * 1024, max_bytes + 1)
    try:
        first = reader(chunk_size)
    except TypeError:
        # Some simple response doubles only support ``read()`` without a size.
        data = reader()
        if len(data) > max_bytes:
            raise ResponseTooLargeError(
                f"Response exceeds the {max_bytes} byte limit."
            )
        return data
    chunks = [first]
    total = len(first)
    if total > max_bytes:
        raise ResponseTooLargeError(
            f"Response exceeds the {max_bytes} byte limit."
        )
    while True:
        chunk = reader(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ResponseTooLargeError(
                f"Response exceeds the {max_bytes} byte limit."
            )
        chunks.append(chunk)
    return b"".join(chunks)


class _ValidatingRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        absolute = urljoin(req.full_url, newurl)
        validate_outbound_url(absolute)
        return super().redirect_request(
            req, fp, code, msg, headers, newurl
        )


_OPENER = None


def checked_opener(*handlers):
    """Build an opener whose redirects are validated like initial URLs."""
    return build_opener(_ValidatingRedirectHandler(), *handlers)


def _default_opener():
    global _OPENER
    if _OPENER is None:
        _OPENER = checked_opener()
    return _OPENER


def open_url(
    url_or_request,
    data=None,
    timeout: int | float | None = None,
    *,
    context=None,
    strict: bool | None = None,
    opener=None,
):
    """Validate a URL before opening it with urllib and a timeout."""
    if isinstance(url_or_request, Request):
        url = url_or_request.full_url
        request = url_or_request
    elif isinstance(url_or_request, str):
        url = url_or_request
        request = Request(url, data=data) if data is not None else url
    else:
        raise UnsafeURLError("Enter a valid URL.")
    validate_outbound_url(url, strict=strict)
    if timeout is None:
        timeout = int(getattr(settings, "PRESERVARR_HTTP_TIMEOUT", 30))
    if opener is not None:
        return opener.open(request, timeout=timeout)
    if context is not None:
        return build_opener(
            _ValidatingRedirectHandler(), HTTPSHandler(context=context)
        ).open(request, timeout=timeout)
    return _default_opener().open(request, timeout=timeout)


urlopen = open_url

__all__ = [
    "ResponseTooLargeError",
    "UnsafeURLError",
    "checked_opener",
    "open_url",
    "read_limited",
    "urlopen",
    "validate_host",
    "validate_outbound_url",
]
