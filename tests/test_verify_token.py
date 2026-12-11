import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch, MagicMock, AsyncMock

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm
from warnings import warn

from clerk_backend_api.security import verifytoken
from clerk_backend_api.security.verifytoken import (
    verify_token,
    verify_token_async,
    _get_remote_jwt_key,
    _get_remote_jwt_key_async,
)
from clerk_backend_api.security.types import TokenCategory, TokenVerificationError, TokenVerificationErrorReason, VerifyTokenOptions, TokenType

from .conftest import has_env_vars


class TestJwtVerification:
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SECRET_KEY']),
        reason="CLERK_SECRET_KEY environment variable must be set"
    )
    def test_verify_token_invalid_token(self, vt_options):

        vt_options.jwt_key = None

        with pytest.raises(TokenVerificationError) as exc_info:
            verify_token('invalid.session.token', vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID

    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SECRET_KEY']),
        reason="CLERK_SECRET_KEY environment variable must be set"
    )
    def test_verify_token_public_key_invalid_kid(self, vt_options):

        vt_options.jwt_key = None
        dummy_token = jwt.encode({}, "dummy_secret", headers={'cat': TokenCategory.SESSION_TOKEN.value})

        with pytest.raises(TokenVerificationError) as exc_info:
            verify_token(dummy_token, vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_KID_MISMATCH

    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SESSION_TOKEN']),
        reason="CLERK_SESSION_TOKEN environment variable must be set"
    )
    def test_verify_token_missing_secret_key(self, session_token, vt_options):

        vt_options.jwt_key = None
        vt_options.secret_key = None

        with pytest.raises(TokenVerificationError) as exc_info:
            verify_token(session_token, vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.SECRET_KEY_MISSING

    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SESSION_TOKEN']),
        reason="CLERK_SESSION_TOKEN environment variable must be set"
    )
    def test_verify_token_invalid_secret_key(self, session_token, vt_options):

        vt_options.jwt_key = None
        vt_options.secret_key = 'sk_test_invalid'

        with pytest.raises(TokenVerificationError) as exc_info:
            verify_token(session_token, vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_FAILED_TO_LOAD

    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SESSION_TOKEN']),
        reason="CLERK_SESSION_TOKEN environment variable must be set"
    )
    def test_verify_token_invalid_jwt_key(self, session_token, vt_options):

        vt_options.jwt_key = 'invalid_pem_key'

        with pytest.raises(TokenVerificationError) as exc_info:
            verify_token(session_token, vt_options)

        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_FAILED_TO_RESOLVE


    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SECRET_KEY', 'CLERK_SESSION_TOKEN']),
        reason="CLERK_SECRET_KEY and CLERK_SESSION_TOKEN environment variables must be set"
    )
    def test_verify_token_remote_ok(self, session_token, vt_options):

        vt_options.jwt_key = None

        self._assert_payload(session_token, vt_options)

    @pytest.mark.skipif(
        not has_env_vars(['CLERK_JWT_KEY', 'CLERK_SESSION_TOKEN']),
        reason="CLERK_JWT_KEY and CLERK_SESSION_TOKEN environment variables must be set"
    )
    def test_verify_token_local_ok(self, session_token, vt_options):

        assert vt_options.jwt_key is not None

        self._assert_payload(session_token, vt_options)

    def _assert_payload(self, session_token: str, vt_options: VerifyTokenOptions):
        payload = {}
        expired = False

        try:
            payload = verify_token(session_token, vt_options)
        except TokenVerificationError as e:
            if e.reason != TokenVerificationErrorReason.TOKEN_EXPIRED:
                raise
            expired = True
            warn("the provided session token is expired.")

        if expired:
            assert payload == {}
        else:
            assert payload.get('azp') in vt_options.authorized_parties  # type:ignore


class TestJwtVerificationAsync:
    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SECRET_KEY']),
        reason="CLERK_SECRET_KEY environment variable must be set"
    )
    async def test_verify_token_invalid_token(self, vt_options):

        vt_options.jwt_key = None

        with pytest.raises(TokenVerificationError) as exc_info:
            await verify_token_async('invalid.session.token', vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SECRET_KEY']),
        reason="CLERK_SECRET_KEY environment variable must be set"
    )
    async def test_verify_token_public_key_invalid_kid(self, vt_options):

        vt_options.jwt_key = None
        dummy_token = jwt.encode({}, "dummy_secret", headers={'cat': TokenCategory.SESSION_TOKEN.value})

        with pytest.raises(TokenVerificationError) as exc_info:
            await verify_token_async(dummy_token, vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_KID_MISMATCH

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SESSION_TOKEN']),
        reason="CLERK_SESSION_TOKEN environment variable must be set"
    )
    async def test_verify_token_missing_secret_key(self, session_token, vt_options):

        vt_options.jwt_key = None
        vt_options.secret_key = None

        with pytest.raises(TokenVerificationError) as exc_info:
            await verify_token_async(session_token, vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.SECRET_KEY_MISSING

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SESSION_TOKEN']),
        reason="CLERK_SESSION_TOKEN environment variable must be set"
    )
    async def test_verify_token_invalid_secret_key(self, session_token, vt_options):

        vt_options.jwt_key = None
        vt_options.secret_key = 'sk_test_invalid'

        with pytest.raises(TokenVerificationError) as exc_info:
            await verify_token_async(session_token, vt_options)
        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_FAILED_TO_LOAD

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SESSION_TOKEN']),
        reason="CLERK_SESSION_TOKEN environment variable must be set"
    )
    async def test_verify_token_invalid_jwt_key(self, session_token, vt_options):

        vt_options.jwt_key = 'invalid_pem_key'

        with pytest.raises(TokenVerificationError) as exc_info:
            await verify_token_async(session_token, vt_options)

        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_FAILED_TO_RESOLVE

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_SECRET_KEY', 'CLERK_SESSION_TOKEN']),
        reason="CLERK_SECRET_KEY and CLERK_SESSION_TOKEN environment variables must be set"
    )
    async def test_verify_token_remote_ok(self, session_token, vt_options):

        vt_options.jwt_key = None

        await self._assert_payload(session_token, vt_options)

    @pytest.mark.asyncio
    @pytest.mark.skipif(
        not has_env_vars(['CLERK_JWT_KEY', 'CLERK_SESSION_TOKEN']),
        reason="CLERK_JWT_KEY and CLERK_SESSION_TOKEN environment variables must be set"
    )
    async def test_verify_token_local_ok(self, session_token, vt_options):

        assert vt_options.jwt_key is not None

        await self._assert_payload(session_token, vt_options)

    async def _assert_payload(self, session_token: str, vt_options: VerifyTokenOptions):
        payload = {}
        expired = False

        try:
            payload = await verify_token_async(session_token, vt_options)
        except TokenVerificationError as e:
            if e.reason != TokenVerificationErrorReason.TOKEN_EXPIRED:
                raise
            expired = True
            warn("the provided session token is expired.")

        if expired:
            assert payload == {}
        else:
            assert payload.get('azp') in vt_options.authorized_parties  # type:ignore


class TestVerifyToken:
    @pytest.fixture
    def options(self):
        return VerifyTokenOptions(
            secret_key="test_secret",
            audience="test_audience",
            jwt_key=None,
            api_url="https://api.clerk.dev",
            api_version="v1",
            clock_skew_in_ms=0,
            authorized_parties=None
        )

    @pytest.fixture
    def options_mt(self):
        return VerifyTokenOptions(
            secret_key=None,
            machine_secret_key="some_machine_secret",
            audience="test_audience",
            jwt_key=None,
            api_url="https://api.clerk.dev",
            api_version="v1",
            clock_skew_in_ms=0,
            authorized_parties=None
        )


    @patch("httpx.Client.post")
    def test_verify_machine_token_success(self, mock_post, options):
        token = "mt_exampletoken"
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"subject": "machine_123"}
        mock_post.return_value = response

        result = verify_token(token, options)

        assert result == {"subject": "machine_123"}
        mock_post.assert_called_once()

    def test_verify_machine_token_v2_success(self, options_mt):
        token = "mt_exampletoken"
        response_data = {"subject": "machine_v2_123"}

        with patch("httpx.Client.post") as mock_post:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = response_data
            mock_post.return_value = mock_response

            result = verify_token(token, options_mt)

            assert result == response_data
            mock_post.assert_called_once()
            # verify auth header has machine secret key
            headers = mock_post.call_args[1]['headers']
            assert headers['Authorization'] == f'Bearer {options_mt.machine_secret_key}'

    @patch("httpx.Client.post")
    def test_verify_oauth_token_success(self, mock_post, options):
        token = "oat_exampletoken"
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"subject": "oauth_456"}
        mock_post.return_value = response

        result = verify_token(token, options)

        assert result == {"subject": "oauth_456"}
        mock_post.assert_called_once()

    @patch("httpx.Client.post")
    def test_verify_api_key_success(self, mock_post, options):
        token = "ak_exampletoken"
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"subject": "apikey_789"}
        mock_post.return_value = response

        result = verify_token(token, options)

        assert result == {"subject": "apikey_789"}
        mock_post.assert_called_once()

    @patch("httpx.Client.post")
    def test_verify_machine_token_http_error(self, mock_post, options):
        token = "mt_broken_token"
        response = MagicMock()
        response.status_code = 403
        response.json.return_value = {"error": "unauthorized"}
        mock_post.return_value = response

        with pytest.raises(TokenVerificationError) as exc_info:
            verify_token(token, options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID


class TestVerifyTokenAsync:
    @pytest.fixture
    def options(self):
        return VerifyTokenOptions(
            secret_key="test_secret",
            audience="test_audience",
            jwt_key=None,
            api_url="https://api.clerk.dev",
            api_version="v1",
            clock_skew_in_ms=0,
            authorized_parties=None
        )

    @pytest.fixture
    def options_mt(self):
        return VerifyTokenOptions(
            secret_key=None,
            machine_secret_key="some_machine_secret",
            audience="test_audience",
            jwt_key=None,
            api_url="https://api.clerk.dev",
            api_version="v1",
            clock_skew_in_ms=0,
            authorized_parties=None
        )

    @pytest.mark.asyncio
    async def test_verify_machine_token_success(self, options):
        token = "mt_exampletoken"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"subject": "machine_123"}

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_response
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("clerk_backend_api.security.verifytoken.httpx.AsyncClient", return_value=mock_client):
            result = await verify_token_async(token, options)

        assert result == {"subject": "machine_123"}
        mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_verify_machine_token_v2_success(self, options_mt):
        token = "mt_exampletoken"
        response_data = {"subject": "machine_v2_123"}

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = response_data

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_response
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("clerk_backend_api.security.verifytoken.httpx.AsyncClient", return_value=mock_client):
            result = await verify_token_async(token, options_mt)

        assert result == response_data
        mock_client.post.assert_called_once()
        headers = mock_client.post.call_args[1]['headers']
        assert headers['Authorization'] == f'Bearer {options_mt.machine_secret_key}'

    @pytest.mark.asyncio
    async def test_verify_oauth_token_success(self, options):
        token = "oat_exampletoken"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"subject": "oauth_456"}

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_response
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("clerk_backend_api.security.verifytoken.httpx.AsyncClient", return_value=mock_client):
            result = await verify_token_async(token, options)

        assert result == {"subject": "oauth_456"}
        mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_verify_api_key_success(self, options):
        token = "ak_exampletoken"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"subject": "apikey_789"}

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_response
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("clerk_backend_api.security.verifytoken.httpx.AsyncClient", return_value=mock_client):
            result = await verify_token_async(token, options)

        assert result == {"subject": "apikey_789"}
        mock_client.post.assert_called_once()

    @pytest.mark.asyncio
    async def test_verify_machine_token_http_error(self, options):
        token = "mt_broken_token"
        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_response.json.return_value = {"error": "unauthorized"}

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_response
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("clerk_backend_api.security.verifytoken.httpx.AsyncClient", return_value=mock_client):
            with pytest.raises(TokenVerificationError) as exc_info:
                await verify_token_async(token, options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID


class TestJwksCacheInstanceScoping:
    """Regression tests for AISEC-82.

    The JWKS cache was keyed on the bare `kid`. Since a Clerk `kid` is the
    instance id, a key cached for one instance was a direct hit for another
    instance's verification in the same process, so a token minted by
    instance B authenticated against instance A.
    """

    @staticmethod
    def _tenant(kid):
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
        jwk.update({'kid': kid, 'alg': 'RS256', 'use': 'sig'})
        token = jwt.encode({'sub': f'user_{kid}'}, key, algorithm='RS256', headers={'kid': kid})
        return jwk, token

    def _fixtures(self, suffix):
        # The module-level cache outlives each test, so kids must be unique.
        jwk_a, _ = self._tenant(f'ins_a_{suffix}')
        jwk_b, token_b = self._tenant(f'ins_b_{suffix}')
        jwks = {'sk_test_a': {'keys': [jwk_a]}, 'sk_test_b': {'keys': [jwk_b]}}
        fetched = []

        def fetch(options):
            fetched.append(options.secret_key)
            return jwks[options.secret_key]

        return token_b, fetched, fetch

    def test_cached_key_is_not_served_to_another_instance(self):
        token_b, fetched, fetch = self._fixtures('sync')
        opts_a = VerifyTokenOptions(secret_key='sk_test_a')
        opts_b = VerifyTokenOptions(secret_key='sk_test_b')

        with patch('clerk_backend_api.security.verifytoken._fetch_jwks', side_effect=fetch):
            pem_b = _get_remote_jwt_key(token_b, opts_b)
            assert fetched == ['sk_test_b']

            # Instance A must miss the cache and fetch its own JWKS, which
            # has no such kid.
            with pytest.raises(TokenVerificationError) as exc_info:
                _get_remote_jwt_key(token_b, opts_a)
            assert exc_info.value.reason == TokenVerificationErrorReason.JWK_KID_MISMATCH
            assert fetched == ['sk_test_b', 'sk_test_a']

            # Instance B's own entry is still cached.
            assert _get_remote_jwt_key(token_b, opts_b) == pem_b
            assert fetched == ['sk_test_b', 'sk_test_a']

    @pytest.mark.asyncio
    async def test_cached_key_is_not_served_to_another_instance_async(self):
        token_b, fetched, fetch = self._fixtures('async')
        opts_a = VerifyTokenOptions(secret_key='sk_test_a')
        opts_b = VerifyTokenOptions(secret_key='sk_test_b')

        async def fetch_async(options):
            return fetch(options)

        with patch('clerk_backend_api.security.verifytoken._fetch_jwks_async', side_effect=fetch_async):
            pem_b = await _get_remote_jwt_key_async(token_b, opts_b)
            assert fetched == ['sk_test_b']

            with pytest.raises(TokenVerificationError) as exc_info:
                await _get_remote_jwt_key_async(token_b, opts_a)
            assert exc_info.value.reason == TokenVerificationErrorReason.JWK_KID_MISMATCH
            assert fetched == ['sk_test_b', 'sk_test_a']

            assert await _get_remote_jwt_key_async(token_b, opts_b) == pem_b
            assert fetched == ['sk_test_b', 'sk_test_a']


# Generating keys is slow, so the tests below share them. The JWKS cache is
# module-level and scoped per secret key, so each test gets its own secret key
# from _options() and starts with an empty cache.
_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=3072)
_OTHER_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=3072)
# Instances sign with 2048-bit RSA keys today and are moving to 3072-bit keys.
_RSA_KEYS_BY_SIZE = {
    2048: rsa.generate_private_key(public_exponent=65537, key_size=2048),
    3072: _RSA_KEY,
}
_EC_KEY = ec.generate_private_key(ec.SECP256R1())
_P384_KEY = ec.generate_private_key(ec.SECP384R1())

_RSA_KID = 'ins_es256test'
# ES256 keys use a composite kid: ins_<instance id>:<key id>.
_EC_KID = 'ins_es256test:ik_es256test'


def _jwk(private_key, kid, alg=None):
    public_key = private_key.public_key()
    if isinstance(public_key, rsa.RSAPublicKey):
        jwk = json.loads(RSAAlgorithm.to_jwk(public_key))
    else:
        jwk = json.loads(ECAlgorithm.to_jwk(public_key))
    jwk.update({'kid': kid, 'use': 'sig'})
    if alg is not None:
        jwk['alg'] = alg
    return jwk


def _rsa_jwk():
    return _jwk(_RSA_KEY, _RSA_KID, 'RS256')


def _ec_jwk():
    return _jwk(_EC_KEY, _EC_KID, 'ES256')


def _pem(private_key):
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode('utf-8')


def _token(private_key, alg, kid, cat=TokenCategory.SESSION_TOKEN.value, **claims):
    payload = {'sub': 'user_123', 'exp': int(time.time()) + 60, **claims}
    headers = {'kid': kid} if cat is None else {'kid': kid, 'cat': cat}
    return jwt.encode(payload, private_key, algorithm=alg, headers=headers)


def _handmade_token(alg, kid, hmac_secret=None):
    """ An unsigned (alg none) or HS256 token. Built by hand because PyJWT
    refuses to use a PEM as an HMAC secret, which is the algorithm-confusion
    attack these tokens attempt. """
    def segment(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode('utf-8')).rstrip(b'=')

    header = {'alg': alg, 'typ': 'JWT', 'kid': kid, 'cat': TokenCategory.SESSION_TOKEN.value}
    signing_input = segment(header) + b'.' + segment({'sub': 'user_123', 'exp': int(time.time()) + 60})
    signature = b''
    if hmac_secret is not None:
        signature = base64.urlsafe_b64encode(hmac.new(hmac_secret, signing_input, hashlib.sha256).digest()).rstrip(b'=')
    return (signing_input + b'.' + signature).decode('utf-8')


def _options(**overrides):
    return VerifyTokenOptions(**{'secret_key': f'sk_test_{uuid.uuid4().hex}', **overrides})


class _FakeJwks:
    """ Stands in for Clerk's JWKS endpoint. Each fetch returns the next served
    key set; the last one repeats. """

    def __init__(self):
        self.key_sets = [[]]
        self.calls = 0

    def serve(self, *key_sets):
        self.key_sets = list(key_sets)

    def fetch(self, _options):
        self.calls += 1
        return {'keys': self.key_sets[min(self.calls, len(self.key_sets)) - 1]}

    async def fetch_async(self, options):
        return self.fetch(options)


@pytest.fixture
def jwks():
    fake = _FakeJwks()
    with patch('clerk_backend_api.security.verifytoken._fetch_jwks', side_effect=fake.fetch), \
            patch('clerk_backend_api.security.verifytoken._fetch_jwks_async', side_effect=fake.fetch_async):
        yield fake


@pytest.fixture(params=['sync', 'async'])
def verify(request):
    if request.param == 'sync':
        return verify_token
    return lambda token, options: asyncio.run(verify_token_async(token, options))


class TestSessionTokenAlgorithms:
    """ Session tokens may be signed with RS256 (instance RSA key, kid
    `ins_<id>`) or ES256 (instance P-256 key, kid `ins_<id>:<key id>`). The
    key decides which algorithm verifies: the token header only picks one of
    the algorithms the key allows. """

    @pytest.mark.parametrize('signing_key, alg, kid', [
        (_EC_KEY, 'ES256', _EC_KID),
        (_RSA_KEY, 'RS256', _RSA_KID),
    ], ids=['es256', 'rs256'])
    def test_token_verifies_against_jwks_key(self, verify, jwks, signing_key, alg, kid):
        jwks.serve([_rsa_jwk(), _ec_jwk()])

        payload = verify(_token(signing_key, alg, kid), _options())

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 1

    @pytest.mark.parametrize('key, alg', [
        (_EC_KEY, 'ES256'),
        (_RSA_KEY, 'RS256'),
    ], ids=['es256', 'rs256'])
    def test_token_verifies_against_pinned_pem_without_network(self, verify, jwks, key, alg):
        options = _options(jwt_key=_pem(key))

        payload = verify(_token(key, alg, _EC_KID), options)

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 0

    def test_one_jwks_fetch_serves_rsa_and_ec_kids(self, verify, jwks):
        jwks.serve([_rsa_jwk(), _ec_jwk()])
        options = _options()

        verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)
        verify(_token(_EC_KEY, 'ES256', _EC_KID), options)

        assert jwks.calls == 1

    @pytest.mark.parametrize('signing_key, alg, jwk', [
        (_EC_KEY, 'ES256', _jwk(_RSA_KEY, _RSA_KID, 'RS256')),
        (_EC_KEY, 'ES256', _jwk(_RSA_KEY, _RSA_KID)),
        (_RSA_KEY, 'RS256', _jwk(_EC_KEY, _RSA_KID, 'ES256')),
        (_RSA_KEY, 'RS256', _jwk(_EC_KEY, _RSA_KID)),
        (_RSA_KEY, 'RS384', _jwk(_RSA_KEY, _RSA_KID, 'RS256')),
    ], ids=[
        'es256_header_rsa_jwk',
        'es256_header_rsa_jwk_without_alg',
        'rs256_header_ec_jwk',
        'rs256_header_ec_jwk_without_alg',
        'rs384_header_rs256_jwk',
    ])
    def test_token_alg_the_jwks_key_does_not_allow_is_rejected_without_refetch(self, verify, jwks, signing_key, alg, jwk):
        jwks.serve([jwk])

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(signing_key, alg, _RSA_KID), _options())

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID_SIGNATURE
        assert jwks.calls == 1

    @pytest.mark.parametrize('signing_key, alg, pem_key', [
        (_EC_KEY, 'ES256', _RSA_KEY),
        (_RSA_KEY, 'RS256', _EC_KEY),
    ], ids=['es256_token_rsa_pem', 'rs256_token_ec_pem'])
    def test_token_alg_the_pinned_pem_does_not_allow_is_rejected(self, verify, jwks, signing_key, alg, pem_key):
        # No secret key, so there is no JWKS to fall back to.
        options = VerifyTokenOptions(jwt_key=_pem(pem_key))

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(signing_key, alg, _RSA_KID), options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID_SIGNATURE
        assert jwks.calls == 0

    @pytest.mark.parametrize('token', [
        _handmade_token('none', _RSA_KID),
        _handmade_token('HS256', _RSA_KID, hmac_secret=_pem(_RSA_KEY).encode('utf-8')),
        _token(_P384_KEY, 'ES384', _RSA_KID),
    ], ids=['none', 'hs256_keyed_with_public_pem', 'es384'])
    @pytest.mark.parametrize('pinned', [False, True], ids=['jwks', 'pem'])
    def test_unsupported_alg_is_rejected(self, verify, jwks, token, pinned):
        jwks.serve([_rsa_jwk()])
        options = _options(jwt_key=_pem(_RSA_KEY)) if pinned else _options()

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(token, options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID

    def test_unusable_jwks_keys_do_not_break_the_others(self, verify, jwks):
        jwks.serve([
            {'kty': 'OKP', 'crv': 'Ed25519', 'kid': 'ins_es256test:ik_okp', 'x': 'AAAA'},
            _jwk(_P384_KEY, 'ins_es256test:ik_p384', 'ES384'),
            {'kty': 'RSA', 'kid': 'ins_es256test:ik_malformed'},
            {'kty': 'EC', 'crv': 'P-256', 'x': 'no-kid'},
            _ec_jwk(),
        ])

        payload = verify(_token(_EC_KEY, 'ES256', _EC_KID), _options())

        assert payload['sub'] == 'user_123'


class TestTokenCategory:

    @pytest.mark.parametrize('cat', [TokenCategory.SESSION_TOKEN.value, TokenCategory.JWT_TEMPLATE.value],
                             ids=['session', 'jwt_template'])
    def test_session_and_template_categories_verify(self, verify, jwks, cat):
        jwks.serve([_ec_jwk()])

        payload = verify(_token(_EC_KEY, 'ES256', _EC_KID, cat=cat), _options())

        assert payload['sub'] == 'user_123'

    @pytest.mark.parametrize('cat', [None, 'cl_B7d4PD333AAA', 'cl_B7d4PD444AAA', 'other', 111,
                                     [TokenCategory.SESSION_TOKEN.value]],
                             ids=['absent', 'm2m', 'id_token', 'unknown', 'number', 'list'])
    @pytest.mark.parametrize('pinned', [False, True], ids=['jwks', 'pem'])
    def test_other_categories_are_rejected_before_key_lookup(self, verify, jwks, cat, pinned):
        jwks.serve([_ec_jwk()])
        options = _options(jwt_key=_pem(_EC_KEY)) if pinned else _options()

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_EC_KEY, 'ES256', _EC_KID, cat=cat), options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID
        assert jwks.calls == 0

    @pytest.mark.parametrize('pinned', [False, True], ids=['jwks', 'pem'])
    def test_handshake_token_is_rejected(self, verify, jwks, pinned):
        jwks.serve([_ec_jwk()])
        options = _options(jwt_key=_pem(_EC_KEY)) if pinned else _options()
        token = jwt.encode({'handshake': ['__session=; Max-Age=0']}, _EC_KEY, algorithm='ES256',
                           headers={'kid': _EC_KID, 'cat': TokenCategory.SESSION_TOKEN.value})

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(token, options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID

    @pytest.mark.parametrize('cat', [TokenCategory.SESSION_TOKEN.value, TokenCategory.JWT_TEMPLATE.value],
                             ids=['session', 'jwt_template'])
    @pytest.mark.parametrize('missing', ['sub', 'exp'])
    def test_token_without_sub_or_exp_is_rejected(self, verify, jwks, cat, missing):
        jwks.serve([_ec_jwk()])
        claims = {'sub': 'user_123', 'exp': int(time.time()) + 60}
        del claims[missing]
        token = jwt.encode(claims, _EC_KEY, algorithm='ES256', headers={'kid': _EC_KID, 'cat': cat})

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(token, _options())

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID


class TestRsaKeySizes:
    """ Instances sign with 2048-bit RSA keys today and are moving to
    3072-bit keys, so both sizes must verify, whether the key is pinned (with
    or without the PEM header and footer) or fetched from the JWKS. """

    @pytest.mark.parametrize('bits', sorted(_RSA_KEYS_BY_SIZE))
    @pytest.mark.parametrize('pem_form', ['with_header', 'without_header'])
    def test_token_verifies_against_pinned_pem(self, verify, jwks, bits, pem_form):
        key = _RSA_KEYS_BY_SIZE[bits]
        pem = _pem(key)
        if pem_form == 'without_header':
            pem = ''.join(line for line in pem.splitlines() if not line.startswith('-----'))

        payload = verify(_token(key, 'RS256', _RSA_KID), _options(jwt_key=pem))

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 0

    @pytest.mark.parametrize('bits', sorted(_RSA_KEYS_BY_SIZE))
    def test_token_verifies_against_jwks_key(self, verify, jwks, bits):
        key = _RSA_KEYS_BY_SIZE[bits]
        jwks.serve([_jwk(key, _RSA_KID, 'RS256')])

        payload = verify(_token(key, 'RS256', _RSA_KID), _options())

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 1


class TestSessionTokenJwksRefetch:

    def test_unknown_kid_refetches_jwks_once_and_verifies(self, verify, jwks):
        # GIVEN a cached JWKS that predates the instance's ES256 key
        jwks.serve([_rsa_jwk()], [_rsa_jwk(), _ec_jwk()])
        options = _options()
        verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)
        assert jwks.calls == 1

        # WHEN an ES256 token arrives, THEN one refetch picks up the new key
        assert verify(_token(_EC_KEY, 'ES256', _EC_KID), options)['sub'] == 'user_123'
        assert jwks.calls == 2

        # and later tokens with that kid are served from the cache.
        verify(_token(_EC_KEY, 'ES256', _EC_KID), options)
        assert jwks.calls == 2

    def test_unknown_kid_fails_after_one_refetch(self, verify, jwks):
        jwks.serve([_rsa_jwk()])
        options = _options()
        verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_EC_KEY, 'ES256', 'ins_es256test:ik_unknown'), options)

        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_KID_MISMATCH
        assert _RSA_KID not in str(exc_info.value)
        assert jwks.calls == 2

    def test_refetch_stops_trusting_keys_removed_from_jwks(self, verify, jwks):
        # GIVEN the RSA key is cached, then the JWKS replaces it with the EC key
        jwks.serve([_rsa_jwk()], [_ec_jwk()])
        options = _options()
        verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)
        verify(_token(_EC_KEY, 'ES256', _EC_KID), options)

        # THEN the refetch replaced the cached set, so the RSA kid is gone.
        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)

        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_KID_MISMATCH
        assert jwks.calls == 3

    def test_signature_failure_does_not_refetch_jwks(self, verify, jwks):
        # The cached key for the kid is stale and the JWKS now has the new one,
        # but a bad signature is final until the cache expires.
        jwks.serve([_jwk(_OTHER_RSA_KEY, _RSA_KID, 'RS256')], [_rsa_jwk()])
        options = _options()

        for _ in range(2):
            with pytest.raises(TokenVerificationError) as exc_info:
                verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)
            assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID_SIGNATURE

        assert jwks.calls == 1

    def test_cache_is_scoped_per_api_version(self, verify, jwks):
        jwks.serve([_ec_jwk()])
        secret_key = f'sk_test_{uuid.uuid4().hex}'
        token = _token(_EC_KEY, 'ES256', _EC_KID)

        verify(token, VerifyTokenOptions(secret_key=secret_key, api_version='v1'))
        verify(token, VerifyTokenOptions(secret_key=secret_key, api_version='v2'))

        assert jwks.calls == 2

    def test_expired_token_is_rejected(self, verify, jwks):
        jwks.serve([_ec_jwk()])

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_EC_KEY, 'ES256', _EC_KID, exp=int(time.time()) - 60), _options())

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_EXPIRED


class TestSessionTokenPinnedPemFallback:

    def test_pinned_pem_signature_failure_does_not_fall_back(self, verify, jwks):
        # A PEM that can verify RS256 but holds the wrong key is a hard failure,
        # even with a secret key configured.
        jwks.serve([_rsa_jwk()])
        options = _options(jwt_key=_pem(_OTHER_RSA_KEY))

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID_SIGNATURE
        assert jwks.calls == 0

    @pytest.mark.parametrize('jwt_key, key, alg', [
        (''.join(_pem(_RSA_KEY).strip().splitlines()[1:-1]), _RSA_KEY, 'RS256'),
        (_pem(_RSA_KEY).replace('\n', '\\n'), _RSA_KEY, 'RS256'),
        (_pem(_EC_KEY).replace('\n', '\\n'), _EC_KEY, 'ES256'),
        (''.join(_pem(_EC_KEY).splitlines()), _EC_KEY, 'ES256'),
    ], ids=['rsa_without_header', 'rsa_escaped_newlines', 'ec_escaped_newlines', 'ec_single_line'])
    def test_pinned_pem_is_parsed_like_clerk_backend(self, verify, jwks, jwt_key, key, alg):
        payload = verify(_token(key, alg, _RSA_KID), VerifyTokenOptions(jwt_key=jwt_key))

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 0

    def test_pinned_pkcs1_rsa_pem_is_rejected(self, verify, jwks):
        pkcs1 = _RSA_KEY.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.PKCS1,
        ).decode('utf-8')

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_RSA_KEY, 'RS256', _RSA_KID), VerifyTokenOptions(jwt_key=pkcs1))

        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_FAILED_TO_RESOLVE

    @pytest.mark.parametrize('jwt_key', [_pem(_P384_KEY), 'not a key'], ids=['p384', 'unparseable'])
    def test_unusable_pinned_key_falls_back_to_jwks_for_es256_token(self, verify, jwks, jwt_key):
        jwks.serve([_ec_jwk()])

        payload = verify(_token(_EC_KEY, 'ES256', _EC_KID), _options(jwt_key=jwt_key))

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 1

    @pytest.mark.parametrize('jwt_key', [_pem(_P384_KEY), 'not a key'], ids=['p384', 'unparseable'])
    def test_unusable_pinned_key_rejects_rs256_token(self, verify, jwks, jwt_key):
        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_RSA_KEY, 'RS256', _RSA_KID), _options(jwt_key=jwt_key))

        assert exc_info.value.reason == TokenVerificationErrorReason.JWK_FAILED_TO_RESOLVE
        assert jwks.calls == 0

    def test_pinned_rsa_pem_verifies_rs256_only(self, verify, jwks):
        jwks.serve([_rsa_jwk()])

        with pytest.raises(TokenVerificationError) as exc_info:
            verify(_token(_RSA_KEY, 'RS384', _RSA_KID), VerifyTokenOptions(jwt_key=_pem(_RSA_KEY)))

        assert exc_info.value.reason == TokenVerificationErrorReason.TOKEN_INVALID_SIGNATURE
        assert jwks.calls == 0

    def test_pinned_rsa_pem_falls_back_to_jwks_for_rs384_token(self, verify, jwks):
        jwks.serve([_jwk(_RSA_KEY, _RSA_KID)])
        options = _options(jwt_key=_pem(_RSA_KEY))

        payload = verify(_token(_RSA_KEY, 'RS384', _RSA_KID), options)

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 1

    def test_ec_pem_falls_back_to_jwks_for_rs256_token(self, verify, jwks, monkeypatch):
        # GIVEN an app that swapped in the instance's new P-256 PEM while
        # RS256 tokens minted before activation are still live
        monkeypatch.setitem(verifytoken._pem_fallback_warning, 'logged', False)
        jwks.serve([_rsa_jwk(), _ec_jwk()])
        options = _options(jwt_key=_pem(_EC_KEY))

        payload = verify(_token(_RSA_KEY, 'RS256', _RSA_KID), options)

        assert payload['sub'] == 'user_123'
        assert jwks.calls == 1

    def test_rsa_pem_falls_back_to_jwks_for_es256_token_with_one_warning(self, verify, jwks, caplog, monkeypatch):
        # GIVEN an app pinned to the instance's RSA PEM, after the instance
        # started signing with ES256
        monkeypatch.setitem(verifytoken._pem_fallback_warning, 'logged', False)
        jwks.serve([_rsa_jwk(), _ec_jwk()])
        options = _options(jwt_key=_pem(_RSA_KEY))

        with caplog.at_level(logging.WARNING, logger=verifytoken.__name__):
            for _ in range(2):
                assert verify(_token(_EC_KEY, 'ES256', _EC_KID), options)['sub'] == 'user_123'

        assert jwks.calls == 1
        assert len([r for r in caplog.records if 'jwt_key cannot verify ES256' in r.getMessage()]) == 1


class TestJwksFetchPreservesEcKeys:
    """ The JWKS is read from the raw response body, not the generated
    Speakeasy Jwks model, whose key schema has no `y` coordinate. """

    def test_ec_key_from_real_fetch_path_verifies(self):
        response = httpx.Response(200, json={'keys': [_ec_jwk()]})

        with patch('httpx.Client.get', return_value=response) as get:
            payload = verify_token(_token(_EC_KEY, 'ES256', _EC_KID), _options())

        assert payload['sub'] == 'user_123'
        get.assert_called_once()

    def test_ec_key_from_real_fetch_path_verifies_async(self):
        response = httpx.Response(200, json={'keys': [_ec_jwk()]})

        with patch('httpx.AsyncClient.get', new_callable=AsyncMock, return_value=response) as get:
            payload = asyncio.run(verify_token_async(_token(_EC_KEY, 'ES256', _EC_KID), _options()))

        assert payload['sub'] == 'user_123'
        get.assert_called_once()


class TestSessionTokenSharedJwksFetch:
    """ Concurrent cache misses for one instance share one JWKS fetch. """

    def test_concurrent_threads_share_one_fetch(self):
        calls = []

        def slow_fetch(_options):
            calls.append(1)
            time.sleep(0.2)
            return {'keys': [_ec_jwk()]}

        options = _options()
        token = _token(_EC_KEY, 'ES256', _EC_KID)
        with patch('clerk_backend_api.security.verifytoken._fetch_jwks', side_effect=slow_fetch):
            with ThreadPoolExecutor(8) as pool:
                subjects = list(pool.map(lambda _: verify_token(token, options)['sub'], range(8)))

        assert subjects == ['user_123'] * 8
        assert len(calls) == 1

    def test_concurrent_tasks_share_one_fetch(self):
        calls = []

        async def slow_fetch(_options):
            calls.append(1)
            await asyncio.sleep(0.2)
            return {'keys': [_ec_jwk()]}

        options = _options()
        token = _token(_EC_KEY, 'ES256', _EC_KID)

        async def verify_all():
            return await asyncio.gather(*(verify_token_async(token, options) for _ in range(8)))

        with patch('clerk_backend_api.security.verifytoken._fetch_jwks_async', side_effect=slow_fetch):
            payloads = asyncio.run(verify_all())

        assert [p['sub'] for p in payloads] == ['user_123'] * 8
        assert len(calls) == 1

    def test_concurrent_threads_share_one_failed_fetch(self):
        calls = []

        def failing_fetch(_options):
            calls.append(1)
            time.sleep(0.3)
            raise TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD)

        def reason(token, options):
            try:
                verify_token(token, options)
            except TokenVerificationError as e:
                return e.reason

        options = _options()
        token = _token(_EC_KEY, 'ES256', _EC_KID)
        with patch('clerk_backend_api.security.verifytoken._fetch_jwks', side_effect=failing_fetch):
            with ThreadPoolExecutor(6) as pool:
                reasons = list(pool.map(lambda _: reason(token, options), range(6)))

        assert reasons == [TokenVerificationErrorReason.JWK_FAILED_TO_LOAD] * 6
        assert len(calls) == 1

    def test_concurrent_tasks_share_one_failed_fetch(self):
        calls = []

        async def failing_fetch(_options):
            calls.append(1)
            await asyncio.sleep(0.3)
            raise TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD)

        options = _options()
        token = _token(_EC_KEY, 'ES256', _EC_KID)

        async def verify_all():
            return await asyncio.gather(*(verify_token_async(token, options) for _ in range(6)), return_exceptions=True)

        with patch('clerk_backend_api.security.verifytoken._fetch_jwks_async', side_effect=failing_fetch):
            results = asyncio.run(verify_all())

        assert [r.reason for r in results] == [TokenVerificationErrorReason.JWK_FAILED_TO_LOAD] * 6
        assert len(calls) == 1

    @pytest.mark.parametrize('kind', ['sync', 'async'])
    def test_miss_after_a_failed_fetch_fetches_again(self, kind):
        responses = [TokenVerificationError(TokenVerificationErrorReason.JWK_FAILED_TO_LOAD), {'keys': [_ec_jwk()]}]

        def fetch(_options):
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        async def fetch_async(options):
            return fetch(options)

        options = _options()
        token = _token(_EC_KEY, 'ES256', _EC_KID)
        if kind == 'sync':
            run = lambda: verify_token(token, options)
            target, side_effect = '_fetch_jwks', fetch
        else:
            run = lambda: asyncio.run(verify_token_async(token, options))
            target, side_effect = '_fetch_jwks_async', fetch_async

        with patch(f'clerk_backend_api.security.verifytoken.{target}', side_effect=side_effect):
            with pytest.raises(TokenVerificationError):
                run()
            assert run()['sub'] == 'user_123'
