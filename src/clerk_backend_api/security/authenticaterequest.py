import re
from http.cookies import SimpleCookie
from typing import Any, Dict, List, Optional

from .machine import is_machine_token, get_token_type
from .types import Requestish, AuthenticateRequestOptions, RequestState, AuthStatus, AuthErrorReason
from .verifytoken import (
    TokenVerificationError,
    VerifyTokenOptions,
    verify_token,
    verify_token_async,
)


# ASCII digits only: str.isdigit() and the regex \d class both accept other
# Unicode digit forms, which are not valid in a JWT claim.
_DECIMAL_MASK = re.compile(r"[0-9]+")


def _compute_org_permissions(claims: Dict[str, Any]) -> List[str]:
    features_str = claims.get("fea")
    if features_str is None:
        return []

    org_claims = claims.get("o", {})
    permissions_str = org_claims.get("per")
    mappings_str = org_claims.get("fpm")

    if not all(isinstance(s, str) for s in [permissions_str, mappings_str]):
        return []

    features = features_str.split(",")
    permissions = permissions_str.split(",")
    mappings = mappings_str.split(",")

    org_permissions = []

    for idx, mapping in enumerate(mappings):
        if idx >= len(features):
            continue
        feature_parts = features[idx].split(":")
        if len(feature_parts) != 2:
            continue

        scope, feature = feature_parts
        if "o" not in scope:
            continue

        # Only a non-negative decimal integer is a valid mask. A negative value
        # means the issuer overflowed a signed integer while encoding, and
        # bin() renders it as "-0b111...", so the [2:] slice would leave a
        # stray "b" and the remaining digits would grant the magnitude's bits --
        # permissions that were never assigned. Reject rather than guess,
        # mirroring decimalToBinaryBits in @clerk/shared.
        if _DECIMAL_MASK.fullmatch(mapping) is None:
            continue

        binary = bin(int(mapping))[2:].lstrip("0")

        reversed_binary = binary[::-1]

        for i, bit in enumerate(reversed_binary):
            if bit == "1" and i < len(permissions):
                org_permissions.append(f"org:{feature}:{permissions[i]}")

    return org_permissions


def _get_session_token(request: Requestish) -> Optional[str]:
    """Retrieve token from __session cookie or Authorization header."""

    bearer_token = request.headers.get('Authorization')
    if bearer_token is not None:
        scheme, _, token = bearer_token.strip().partition(' ')
        if scheme.lower() == 'bearer' and token.strip():
            return token.strip()

    cookie_header = request.headers.get('cookie')
    if cookie_header is not None:
        if cookie_header is not None:
            cookies = SimpleCookie(cookie_header)
            for key, value in cookies.items():
                if key.startswith("__session"):
                    return value.value

    return None


def _build_verify_token_options(options: AuthenticateRequestOptions, session_token: str):
    """Build VerifyTokenOptions from AuthenticateRequestOptions.

    Returns a VerifyTokenOptions instance, or a RequestState if configuration is missing.
    """
    if is_machine_token(session_token):
        return VerifyTokenOptions(secret_key=options.secret_key) if options.secret_key else VerifyTokenOptions(machine_secret_key=options.machine_secret_key)

    if options.jwt_key:
        return VerifyTokenOptions(
            audience=options.audience,
            authorized_parties=options.authorized_parties,
            # Consulted only when jwt_key cannot verify the token's algorithm
            # (an RSA jwt_key and an ES256 token): see _get_pinned_key.
            secret_key=options.secret_key,
            clock_skew_in_ms=options.clock_skew_in_ms,
            jwt_key=options.jwt_key,
        )
    if options.secret_key:
        return VerifyTokenOptions(
            audience=options.audience,
            authorized_parties=options.authorized_parties,
            secret_key=options.secret_key,
            clock_skew_in_ms=options.clock_skew_in_ms,
            jwt_key=None,
        )

    return RequestState(status=AuthStatus.SIGNED_OUT, reason=AuthErrorReason.SECRET_KEY_MISSING)


def _process_payload(payload: Dict[str, Any]) -> None:
    """Enrich payload with org fields for v2 tokens. Mutates payload in place."""
    if payload is not None and payload.get("v") == 2:
        org_claims = payload.get("o", {})
        if org_claims:
            payload["org_id"] = org_claims.get("id")
            payload["org_slug"] = org_claims.get("slg")
            payload["org_role"] = org_claims.get("rol")

            org_permissions = _compute_org_permissions(payload)
            if org_permissions:
                payload["org_permissions"] = org_permissions


def authenticate_request(request: Requestish, options: AuthenticateRequestOptions) -> RequestState:
    """ Authenticates the session token. Networkless if the options.jwt_key is provided
       and can verify the token's algorithm. Otherwise, performs a network call to retrieve the
       JWKS from Clerk's Backend API: always without a jwt_key, and with one when it cannot verify
       the token's algorithm (an RSA jwt_key and an ES256 token) and a secret key is set."""

    session_token = _get_session_token(request)

    if session_token is None:
        return RequestState(status=AuthStatus.SIGNED_OUT, reason=AuthErrorReason.SESSION_TOKEN_MISSING)

    token_type = get_token_type(session_token)
    if not (token_type.value in options.accepts_token or 'any' in options.accepts_token):
        return RequestState(
            status=AuthStatus.SIGNED_OUT,
            reason=AuthErrorReason.TOKEN_TYPE_NOT_SUPPORTED,
        )

    result = _build_verify_token_options(options, session_token)
    if isinstance(result, RequestState):
        return result
    verify_token_options = result

    try:
        payload = verify_token(session_token, verify_token_options)
        _process_payload(payload)
        return RequestState(status=AuthStatus.SIGNED_IN, token=session_token, payload=payload)

    except TokenVerificationError as e:
        return RequestState(status=AuthStatus.SIGNED_OUT, reason=e.reason)


async def authenticate_request_async(request: Requestish, options: AuthenticateRequestOptions) -> RequestState:
    """ Async variant of authenticate_request. """

    session_token = _get_session_token(request)

    if session_token is None:
        return RequestState(status=AuthStatus.SIGNED_OUT, reason=AuthErrorReason.SESSION_TOKEN_MISSING)

    token_type = get_token_type(session_token)
    if not (token_type.value in options.accepts_token or 'any' in options.accepts_token):
        return RequestState(
            status=AuthStatus.SIGNED_OUT,
            reason=AuthErrorReason.TOKEN_TYPE_NOT_SUPPORTED,
        )

    result = _build_verify_token_options(options, session_token)
    if isinstance(result, RequestState):
        return result
    verify_token_options = result

    try:
        payload = await verify_token_async(session_token, verify_token_options)
        _process_payload(payload)
        return RequestState(status=AuthStatus.SIGNED_IN, token=session_token, payload=payload)

    except TokenVerificationError as e:
        return RequestState(status=AuthStatus.SIGNED_OUT, reason=e.reason)

