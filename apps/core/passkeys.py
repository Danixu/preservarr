"""WebAuthn passkey registration and authentication helpers."""

from __future__ import annotations

import json

from django.conf import settings

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from apps.core.models import Passkey

CHALLENGE_KEY = "preservarr_webauthn_challenge"


class PasskeyError(Exception):
    """A passkey operation could not be completed."""


def _rp_id(request) -> str:
    configured = (getattr(settings, "PRESERVARR_WEBAUTHN_RP_ID", "") or "").strip()
    if configured:
        return configured
    return request.get_host().split(":", 1)[0]


def _origin(request) -> str:
    scheme = "https" if request.is_secure() else request.scheme
    return f"{scheme}://{request.get_host()}"


def _store_challenge(request, challenge: bytes) -> None:
    request.session[CHALLENGE_KEY] = bytes_to_base64url(challenge)
    request.session.modified = True


def _take_challenge(request) -> bytes:
    value = request.session.pop(CHALLENGE_KEY, "")
    request.session.modified = True
    if not value:
        raise PasskeyError("The passkey challenge expired. Try again.")
    return base64url_to_bytes(value)


def registration_options(request, user) -> str:
    from apps.core.models import AppSetting

    from webauthn.helpers.structs import PublicKeyCredentialDescriptor

    exclude = [
        PublicKeyCredentialDescriptor(
            id=base64url_to_bytes(passkey.credential_id)
        )
        for passkey in user.passkeys.all()
    ]
    options = generate_registration_options(
        rp_id=_rp_id(request),
        rp_name=getattr(
            settings, "PRESERVARR_WEBAUTHN_RP_NAME", "Preservarr"
        )
        or AppSetting.get_solo().instance_name,
        user_name=user.get_username(),
        user_id=str(user.pk).encode("utf-8"),
        user_display_name=user.get_username(),
        exclude_credentials=exclude,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    _store_challenge(request, options.challenge)
    return options_to_json(options)


def complete_registration(request, user, credential: dict, name: str = "") -> Passkey:
    challenge = _take_challenge(request)
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=_rp_id(request),
            expected_origin=_origin(request),
        )
    except Exception as exc:
        raise PasskeyError(str(exc)) from exc
    credential_id = bytes_to_base64url(verified.credential_id)
    if Passkey.objects.filter(credential_id=credential_id).exists():
        raise PasskeyError("This passkey is already registered.")
    transports = credential.get("response", {}).get("transports") or []
    if not isinstance(transports, list):
        transports = []
    return Passkey.objects.create(
        user=user,
        name=(name or "Passkey")[:120],
        credential_id=credential_id,
        public_key=bytes_to_base64url(verified.credential_public_key),
        sign_count=verified.sign_count or 0,
        transports=transports,
    )


def authentication_options(request) -> str:
    options = generate_authentication_options(
        rp_id=_rp_id(request),
        allow_credentials=None,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    _store_challenge(request, options.challenge)
    return options_to_json(options)


def complete_authentication(request, credential: dict):
    challenge = _take_challenge(request)
    raw_id = credential.get("rawId") or credential.get("id") or ""
    if not raw_id:
        raise PasskeyError("The browser did not return a credential.")
    passkey = Passkey.objects.select_related("user").filter(
        credential_id=raw_id
    ).first()
    if passkey is None:
        raise PasskeyError("This passkey is not registered on this instance.")
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=_rp_id(request),
            expected_origin=_origin(request),
            credential_public_key=base64url_to_bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count,
        )
    except Exception as exc:
        raise PasskeyError(str(exc)) from exc
    passkey.sign_count = verified.new_sign_count or passkey.sign_count
    from django.utils import timezone

    passkey.last_used_at = timezone.now()
    passkey.save(update_fields=["sign_count", "last_used_at"])
    return passkey.user


def parse_json_body(request) -> dict:
    try:
        return json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PasskeyError("Invalid passkey response.") from exc
