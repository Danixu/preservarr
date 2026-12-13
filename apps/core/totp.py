"""Minimal TOTP (RFC 6238) support used for optional two-factor login.

The implementation uses only the Python standard library and Django's password
hashers for recovery codes, so it does not add another runtime dependency.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from django.contrib.auth.hashers import check_password, make_password

DIGITS = 6
PERIOD = 30
SECRET_BYTES = 20
RECOVERY_CODE_COUNT = 8


def generate_secret() -> str:
    """Return a base32-encoded secret suitable for authenticator apps."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    padded = secret.strip().upper()
    padding = "=" * (-len(padded) % 8)
    return base64.b32decode(padded + padding, casefold=True)


def totp_code(secret: str, *, timestamp: float | None = None) -> str:
    """Return the current six-digit code for ``secret``."""
    counter = int((time.time() if timestamp is None else timestamp) // PERIOD)
    digest = hmac.new(
        _decode_secret(secret),
        struct.pack(">Q", counter),
        hashlib.sha1,
    ).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{value % (10 ** DIGITS):0{DIGITS}d}"


def verify_totp(
    secret: str,
    code: str,
    *,
    timestamp: float | None = None,
    window: int = 1,
) -> bool:
    """Verify a TOTP code, accepting one period of clock drift."""
    cleaned = "".join(character for character in str(code) if character.isdigit())
    if len(cleaned) != DIGITS:
        return False
    now = time.time() if timestamp is None else timestamp
    for offset in range(-window, window + 1):
        candidate = totp_code(secret, timestamp=now + offset * PERIOD)
        if hmac.compare_digest(candidate, cleaned):
            return True
    return False


def provisioning_uri(secret: str, username: str, issuer: str) -> str:
    """Return an ``otpauth://`` URI for authenticator apps."""
    label = quote(f"{issuer}:{username}")
    return (
        f"otpauth://totp/{label}"
        f"?secret={secret}&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}"
    )


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Return new plain-text recovery codes grouped for readability."""
    codes = []
    for _index in range(count):
        raw = secrets.token_hex(4)
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes


def hash_recovery_codes(codes: list[str]) -> list[str]:
    return [make_password(code) for code in codes]


def consume_recovery_code(hashed_codes: list[str], code: str) -> list[str] | None:
    """Return the remaining hashes when ``code`` matches, otherwise ``None``."""
    candidate = code.strip().lower()
    for index, stored in enumerate(hashed_codes or []):
        if check_password(candidate, stored):
            return list(hashed_codes[:index]) + list(hashed_codes[index + 1 :])
    return None
