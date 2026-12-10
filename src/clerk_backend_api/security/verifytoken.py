import asyncio
import base64
import hashlib
import logging
import re
import threading
from datetime import timedelta
from typing import Any, Dict, NamedTuple, Optional, Tuple, Union

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, EllipticCurvePublicKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from .cache import Cache
from .machine import get_token_type
from .types import TokenCategory, TokenType, VerifyTokenOptions, TokenVerificationError, TokenVerificationErrorReason

logger = logging.getLogger(__name__)

# The JWS algorithms a session token may be signed with. Anything else
# (none, HS256, ES384, ...) is rejected before a key is consulted.
_RSA_ALGORITHMS: Tuple[str, ...] = ('RS256', 'RS384', 'RS512')
_EC_ALGORITHMS: Tuple[str, ...] = ('ES256',)
_SUPPORTED_ALGORITHMS = _RSA_ALGORITHMS + _EC_ALGORITHMS


class _VerificationKey(NamedTuple):
    """ A public key and the JWS algorithms it may verify.

    The algorithms come from the key (its type, its curve and the JWK's
    `alg`), never from the token: the token header only selects one of them.
    An RSA key never verifies an ES256 token, and an EC key never verifies
    an RS256 token.
    """

    public_key: Optional[Union[RSAPublicKey, EllipticCurvePublicKey]]
    algorithms: Tuple[str, ...]


class _KeyAlgorithmMismatchError(jwt.InvalidSignatureError):
    """ The key cannot verify the token's algorithm (for example an RSA key and
    an ES256 token). Reported as an invalid signature. """


__jwkcache: Cache[Dict[str, _VerificationKey]] = Cache()

_PEM_HEADER = '-----BEGIN PUBLIC KEY-----'
_PEM_TRAILER = '-----END PUBLIC KEY-----'

# Concurrent cache misses for one instance share a single JWKS fetch: a caller
# that waited while another refreshed the set reads it instead of fetching
# again, so an older, slower response can never overwrite a newer set. A failed
# fetch is shared too, so waiters fail together instead of retrying in turn.
_refresh_generation: Dict[str, int] = {}
_refresh_failures: Dict[str, Exception] = {}
_sync_refresh_locks: Dict[str, threading.Lock] = {}
_async_refresh_locks: Dict[Tuple[str, int], asyncio.Lock] = {}
_refresh_locks_guard = threading.Lock()


def _sync_refresh_lock(scope: str) -> threading.Lock:
    with _refresh_locks_guard:
        return _sync_refresh_locks.setdefault(scope, threading.Lock())


def _async_refresh_lock(scope: str) -> asyncio.Lock:
    key = (scope, id(asyncio.get_running_loop()))
    with _refresh_locks_guard:
        return _async_refresh_locks.setdefault(key, asyncio.Lock())


def _raise_shared_failure(scope: str) -> None:
    failure = _refresh_failures.get(scope)
    if failure is None:
        return
    if isinstance(failure, TokenVerificationError):
        raise TokenVerificationError(failure.reason) from failure
    raise failure

# Logged once per process: see _get_pinned_key.
_pem_fallback_warning = {'logged': False}


def _jwks_cache_key(options: VerifyTokenOptions) -> str:
    """ Scope cached JWKS to the Clerk instance whose credentials fetched it,
    and to the API URL and version they were fetched from.

    A Clerk kid names the instance (`ins_<id>` or `ins_<id>:<key id>`), so
    a cache shared across instances serves one instance's signing key to
    another instance's verification in the same process, letting a token
    minted by instance B authenticate against instance A (AISEC-82).
    """
    return hashlib.sha256(
        f'{options.api_url}\0{options.api_version}\0{options.secret_key}'.encode('utf-8')
    ).hexdigest()


def _verification_key(public_key: Any, jwk_alg: Optional[str] = None) -> _VerificationKey:
    """ Pair a public key with the algorithms it may verify.

    Raises:
        jwt.InvalidKeyError: The key is not an RSA or P-256 public key, or the
            JWK's `alg` does not belong to the key's family.
    """
    if isinstance(public_key, RSAPublicKey):
        family = _RSA_ALGORITHMS
    elif isinstance(public_key, EllipticCurvePublicKey) and isinstance(public_key.curve, SECP256R1):
        family = _EC_ALGORITHMS
    else:
        raise jwt.InvalidKeyError('Expected an RSA or EC P-256 public key.')

    if jwk_alg is None:
        return _VerificationKey(public_key, family)
    if jwk_alg not in family:
        raise jwt.InvalidKeyError(f'The key cannot be used with the {jwk_alg} algorithm.')
    return _VerificationKey(public_key, (jwk_alg,))


def _verification_key_from_jwk(jwk: Dict[str, Any]) -> _VerificationKey:
    """ Build a verification key from a JWK, choosing the parser by `kty`. """
    kty = jwk.get('kty')
    if kty == 'RSA':
        public_key: Any = RSAAlgorithm.from_jwk(jwk)
    elif kty == 'EC':
        public_key = ECAlgorithm.from_jwk(jwk)
    else:
        raise jwt.InvalidKeyError(f'Unsupported key type: {kty}')
    return _verification_key(public_key, jwk.get('alg'))


def _verification_key_from_pem(jwt_key: str) -> _VerificationKey:
    """ Build a verification key from the jwt_key PEM. The header and footer
    are optional, and whitespace and literal `\\n` sequences, as in a PEM
    stored in an environment variable, are ignored. RSA verifies RS256 and
    EC P-256 verifies ES256.

    Any other key, or one that does not parse, becomes an RS256 key that
    verifies nothing: a token of another algorithm then falls back to the
    JWKS when a secret key is set. """
    body = re.sub(r'\\n|\s', '', jwt_key.replace(_PEM_HEADER, '', 1).replace(_PEM_TRAILER, '', 1))
    try:
        public_key = serialization.load_der_public_key(base64.b64decode(body, validate=True))
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return _VerificationKey(None, ('RS256',))
    if isinstance(public_key, RSAPublicKey):
        return _VerificationKey(public_key, ('RS256',))
    if isinstance(public_key, EllipticCurvePublicKey) and isinstance(public_key.curve, SECP256R1):
        return _VerificationKey(public_key, ('ES256',))
    return _VerificationKey(None, ('RS256',))


def _verification_keys_from_jwks(jwks: Any) -> Dict[str, _VerificationKey]:
    """ Index the JWKS signing keys by kid.

    Keys this SDK cannot use (another key type or curve, malformed values)
    are skipped, so one of them never breaks verification with the others.
    """
    keys: Dict[str, _VerificationKey] = {}
    for jwk in jwks:
        if not isinstance(jwk, dict) or not isinstance(jwk.get('kid'), str):
            continue
        try:
            keys[jwk['kid']] = _verification_key_from_jwk(jwk)
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            continue
    return keys


def _token_header(token: str) -> Dict[str, Any]:
    try:
        return jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as e:
        raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID) from e


_VERIFIABLE_TOKEN_CATEGORIES = (TokenCategory.SESSION_TOKEN.value, TokenCategory.JWT_TEMPLATE.value)


def _require_token_category(token: str) -> None:
    if _token_header(token).get('cat') not in _VERIFIABLE_TOKEN_CATEGORIES:
        raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID)


verification_apis = {
    TokenType.MACHINE_TOKEN : '/m2m_tokens/verify',
    TokenType.MACHINE_TOKEN_V2 : '/m2m_tokens/verify',
    TokenType.OAUTH_TOKEN : '/oauth_applications/access_tokens/verify',
    TokenType.API_KEY : '/api_keys/verify',
}

def verify_token(token: str, options: VerifyTokenOptions) -> Dict[str, Any]:
    token_type = get_token_type(token)
    if token_type == TokenType.SESSION_TOKEN:
        return _verify_session_token(token, options)
    if token_type in (TokenType.MACHINE_TOKEN, TokenType.OAUTH_TOKEN, TokenType.API_KEY, TokenType.MACHINE_TOKEN_V2):
        return _verify_machine_token(token, options, token_type)
    raise TokenVerificationError(TokenVerificationErrorReason.INVALID_TOKEN_TYPE)

def _decode_token(token: str, key: _VerificationKey, options: VerifyTokenOptions) -> Dict[str, Any]:
    """Decode a JWT and validate authorized parties.

    The token's `alg` must be one the key permits; jwt.decode is then given
    only that algorithm, so the header cannot switch to another family.
    """
    alg = _token_header(token).get('alg')
    if alg not in _SUPPORTED_ALGORITHMS:
        raise jwt.InvalidAlgorithmError('The specified alg value is not allowed')
    if alg not in key.algorithms:
        raise _KeyAlgorithmMismatchError('The signing key cannot verify the token algorithm')
    if key.public_key is None:
        raise jwt.InvalidKeyError('The jwt_key is not an RSA or P-256 public key.')

    payload = jwt.decode(
        token,
        key.public_key,
        algorithms=[alg],
        audience=options.audience,
        options={'verify_iss': False, 'require': ['exp', 'sub']},
        leeway=timedelta(milliseconds=float(options.clock_skew_in_ms))
    )

    if options.authorized_parties is not None:
        azp = payload.get("azp")
        if azp is None or azp not in options.authorized_parties:
            raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID_AUTHORIZED_PARTIES)

    return payload


def _get_pinned_key(token: str, jwt_key: str, options: VerifyTokenOptions) -> Optional[_VerificationKey]:
    """ Return the jwt_key PEM as a verification key, or None when the
    token should be verified against the JWKS instead.

    That happens only when the PEM cannot verify the token's algorithm at all
    (for example an RSA PEM and an ES256 token after the instance started
    signing with ES256) and a secret key is configured to fetch the JWKS. A
    compatible PEM whose signature check fails never falls back.
    """
    key = _verification_key_from_pem(jwt_key)
    if options.secret_key is None:
        return key

    alg = _token_header(token).get('alg')
    if alg not in _SUPPORTED_ALGORITHMS or alg in key.algorithms:
        return key

    if not _pem_fallback_warning['logged']:
        _pem_fallback_warning['logged'] = True
        logger.warning(
            'The configured jwt_key cannot verify %s session tokens; verifying them with the JWKS '
            'fetched with the secret key instead. Update jwt_key to the current public key from '
            'the Clerk Dashboard to keep verification networkless.',
            alg,
        )
    return None


def _token_verification_error(e: jwt.PyJWTError) -> TokenVerificationError:
    """ Map a PyJWT error to the TokenVerificationError reported to callers. """
    if isinstance(e, jwt.InvalidKeyError):
        reason = TokenVerificationErrorReason.JWK_FAILED_TO_RESOLVE
    elif isinstance(e, jwt.ExpiredSignatureError):
        reason = TokenVerificationErrorReason.TOKEN_EXPIRED
    elif isinstance(e, jwt.InvalidAudienceError):
        reason = TokenVerificationErrorReason.TOKEN_INVALID_AUDIENCE
    elif isinstance(e, jwt.InvalidSignatureError):
        reason = TokenVerificationErrorReason.TOKEN_INVALID_SIGNATURE
    elif isinstance(e, jwt.InvalidIssuedAtError):
        reason = TokenVerificationErrorReason.TOKEN_IAT_IN_THE_FUTURE
    elif isinstance(e, jwt.ImmatureSignatureError):
        reason = TokenVerificationErrorReason.TOKEN_NOT_ACTIVE_YET
    else:
        reason = TokenVerificationErrorReason.TOKEN_INVALID
    return TokenVerificationError(reason)


def _verify_session_token(token: str, options: VerifyTokenOptions) -> Dict[str, Any]:
    """ Verifies a Clerk-generated token signature. Networkless if the options.jwt_key is provided
        and can verify the token's algorithm. Otherwise, performs a network call to retrieve the
        JWKS from Clerk's Backend API: always without a jwt_key, and with one when it cannot verify
        the token's algorithm (an RSA jwt_key and an ES256 token) and a secret key is set.

        Args:
            token (str): The token to verify.
            options (VerifyTokenOptions): Options to configure the verification.
        """
    if options.jwt_key is None and options.secret_key is None:
        raise TokenVerificationError(TokenVerificationErrorReason.SECRET_KEY_MISSING)

    _require_token_category(token)

    try:
        key = _get_pinned_key(token, options.jwt_key, options) if options.jwt_key is not None else None
        if key is not None:
            return _decode_token(token, key, options)

        return _decode_token(token, _get_remote_jwt_key(token, options), options)

    except jwt.PyJWTError as e:
        raise _token_verification_error(e) from e


def _verify_machine_token(token: str, verify_token_options: VerifyTokenOptions, token_type: TokenType) -> Dict[str, Any]:
    payload = {
        'secret' : f"{token}"
    }
    client = httpx.Client(base_url=verify_token_options.api_url)
    endpoint = verification_apis.get(token_type)
    if not endpoint:
        raise TokenVerificationError(TokenVerificationErrorReason.INVALID_TOKEN_TYPE)
    try:
        response = client.post(
            endpoint,
            json=payload,
            headers={
                'Authorization': f'Bearer {verify_token_options.secret_key}' if verify_token_options.secret_key else f'Bearer {verify_token_options.machine_secret_key}',
                'Content-Type': 'application/json'
            }
        )
        if response.status_code != 200:
            raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID)
        return response.json()
    except httpx.HTTPStatusError as e:
        raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID) from e
    except httpx.RequestError as e:
        raise TokenVerificationError(TokenVerificationErrorReason.SERVER_ERROR) from e

def _fetch_jwks(options: VerifyTokenOptions) -> Dict[str, Any]:
    """ Fetch JWKS from Clerk's Backend API."""

    jwks_url = f'{options.api_url}/{options.api_version}/jwks'
    transport = httpx.HTTPTransport(retries=10) # handles ConnectError and ConnectTimeout
    with httpx.Client(transport=transport) as client:
        http_res = None

        for _ in range(10):
            try:
                http_res = client.get(jwks_url, headers={
                    'Accept': 'application/json', 'Authorization': f'Bearer {options.secret_key}'
                })
            except httpx.TimeoutException:
                continue
            break

        if http_res is None or http_res.status_code != 200:
            raise TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD)

        try:
            return http_res.json()
        except Exception as e:
            raise TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD) from e


def _cache_jwks(options: VerifyTokenOptions, jwks: Any) -> Dict[str, _VerificationKey]:
    """ Replace the instance's cached keys with a freshly fetched JWKS, so keys
    removed from it stop being trusted. """
    keys = jwks.get('keys') if isinstance(jwks, dict) else None
    if not isinstance(keys, list):
        raise TokenVerificationError(TokenVerificationErrorReason.JWK_REMOTE_INVALID)

    verification_keys = _verification_keys_from_jwks(keys)
    __jwkcache.set(_jwks_cache_key(options), verification_keys)
    return verification_keys


def _token_kid(token: str) -> str:
    kid = _token_header(token).get('kid')
    if not isinstance(kid, str):
        raise TokenVerificationError(TokenVerificationErrorReason.JWK_KID_MISMATCH)
    return kid


def _cached_key(scope: str, kid: str) -> Optional[_VerificationKey]:
    cached = __jwkcache.get(scope)
    return cached.get(kid) if cached is not None else None


def _get_remote_jwt_key(token: str, options: VerifyTokenOptions) -> _VerificationKey:
    """ Retrieve the JWKS key matching the token's kid from Clerk's Backend API.

    Served from the instance's cache when it holds the kid. A kid missing from
    the cache refetches the JWKS once before failing, so a key added since the
    last fetch is picked up. A bad signature never refetches: a key rotated
    under the same kid is picked up when the cache expires. Concurrent misses
    share one fetch.

    Args:
        token (str): The token from which to extract the kid.
    """
    kid = _token_kid(token)
    scope = _jwks_cache_key(options)
    key = _cached_key(scope, kid)
    if key is not None:
        return key

    generation = _refresh_generation.get(scope, 0)
    with _sync_refresh_lock(scope):
        if _refresh_generation.get(scope, 0) != generation:
            _raise_shared_failure(scope)
        else:
            try:
                _cache_jwks(options, _fetch_jwks(options))
                _refresh_failures.pop(scope, None)
            except Exception as e:
                _refresh_failures[scope] = e
                raise
            finally:
                _refresh_generation[scope] = generation + 1

    key = _cached_key(scope, kid)
    if key is not None:
        return key

    raise TokenVerificationError(TokenVerificationErrorReason.JWK_KID_MISMATCH)


async def verify_token_async(token: str, options: VerifyTokenOptions) -> Dict[str, Any]:
    token_type = get_token_type(token)
    if token_type == TokenType.SESSION_TOKEN:
        return await _verify_session_token_async(token, options)
    if token_type in (TokenType.MACHINE_TOKEN, TokenType.OAUTH_TOKEN, TokenType.API_KEY, TokenType.MACHINE_TOKEN_V2):
        return await _verify_machine_token_async(token, options, token_type)
    raise TokenVerificationError(TokenVerificationErrorReason.INVALID_TOKEN_TYPE)


async def _verify_session_token_async(token: str, options: VerifyTokenOptions) -> Dict[str, Any]:
    """ Async variant of _verify_session_token. """
    if options.jwt_key is None and options.secret_key is None:
        raise TokenVerificationError(TokenVerificationErrorReason.SECRET_KEY_MISSING)

    _require_token_category(token)

    try:
        key = _get_pinned_key(token, options.jwt_key, options) if options.jwt_key is not None else None
        if key is not None:
            return _decode_token(token, key, options)

        return _decode_token(token, await _get_remote_jwt_key_async(token, options), options)

    except jwt.PyJWTError as e:
        raise _token_verification_error(e) from e


async def _verify_machine_token_async(token: str, verify_token_options: VerifyTokenOptions, token_type: TokenType) -> Dict[str, Any]:
    payload = {
        'secret' : f"{token}"
    }
    endpoint = verification_apis.get(token_type)
    if not endpoint:
        raise TokenVerificationError(TokenVerificationErrorReason.INVALID_TOKEN_TYPE)
    try:
        async with httpx.AsyncClient(base_url=verify_token_options.api_url) as client:
            response = await client.post(
                endpoint,
                json=payload,
                headers={
                    'Authorization': f'Bearer {verify_token_options.secret_key}' if verify_token_options.secret_key else f'Bearer {verify_token_options.machine_secret_key}',
                    'Content-Type': 'application/json'
                }
            )
            if response.status_code != 200:
                raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID)
            return response.json()
    except httpx.HTTPStatusError as e:
        raise TokenVerificationError(TokenVerificationErrorReason.TOKEN_INVALID) from e
    except httpx.RequestError as e:
        raise TokenVerificationError(TokenVerificationErrorReason.SERVER_ERROR) from e


async def _fetch_jwks_async(options: VerifyTokenOptions) -> Dict[str, Any]:
    """ Async variant of _fetch_jwks. """

    jwks_url = f'{options.api_url}/{options.api_version}/jwks'
    transport = httpx.AsyncHTTPTransport(retries=10)
    async with httpx.AsyncClient(transport=transport) as client:
        http_res = None

        for _ in range(10):
            try:
                http_res = await client.get(jwks_url, headers={
                    'Accept': 'application/json', 'Authorization': f'Bearer {options.secret_key}'
                })
            except httpx.TimeoutException:
                continue
            break

        if http_res is None or http_res.status_code != 200:
            raise TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD)

        try:
            return http_res.json()
        except Exception as e:
            raise TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD) from e


async def _get_remote_jwt_key_async(token: str, options: VerifyTokenOptions) -> _VerificationKey:
    """ Async variant of _get_remote_jwt_key. """
    kid = _token_kid(token)
    scope = _jwks_cache_key(options)
    key = _cached_key(scope, kid)
    if key is not None:
        return key

    generation = _refresh_generation.get(scope, 0)
    async with _async_refresh_lock(scope):
        if _refresh_generation.get(scope, 0) != generation:
            _raise_shared_failure(scope)
        else:
            try:
                _cache_jwks(options, await _fetch_jwks_async(options))
                _refresh_failures.pop(scope, None)
            except Exception as e:
                _refresh_failures[scope] = e
                raise
            finally:
                _refresh_generation[scope] = generation + 1

    key = _cached_key(scope, kid)
    if key is not None:
        return key

    raise TokenVerificationError(TokenVerificationErrorReason.JWK_KID_MISMATCH)
