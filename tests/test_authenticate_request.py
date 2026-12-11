import asyncio
import json
import time
import uuid
from unittest.mock import patch, AsyncMock

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm
from clerk_backend_api.security.types import AuthenticateRequestOptions, AuthStatus, AuthErrorReason, TokenCategory
from clerk_backend_api.security.verifytoken import TokenVerificationError, TokenVerificationErrorReason, \
    VerifyTokenOptions

from clerk_backend_api import authenticate_request
from clerk_backend_api.security import authenticate_request_async


class MockRequest:
    def __init__(self, headers):
        self._headers = headers

    @property
    def headers(self):
        return self._headers

@pytest.fixture
def session_token():
    return jwt.encode({"sub": "user_123"}, "x" * 32, headers={"cat": TokenCategory.SESSION_TOKEN.value})

@pytest.fixture
def default_options_with_secret_key():
    return AuthenticateRequestOptions(
        secret_key="test-secret",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000
    )

@pytest.fixture
def default_options_with_jwt_key():
    return AuthenticateRequestOptions(
        secret_key=None,
        jwt_key="test-jwt-key",
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000
    )


def make_headers(auth_token=None, cookie=None):
    headers = {}
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    if cookie:
        headers["cookie"] = cookie
    return headers

def assert_verify_called_with(mock_verify, token, opts: AuthenticateRequestOptions):
    assert mock_verify.called
    actual_token, actual_options = mock_verify.call_args.args
    assert actual_token == token
    assert isinstance(actual_options, VerifyTokenOptions)
    assert actual_options.secret_key == opts.secret_key
    assert actual_options.jwt_key == opts.jwt_key
    assert actual_options.audience == opts.audience
    assert actual_options.authorized_parties == opts.authorized_parties
    assert actual_options.clock_skew_in_ms == opts.clock_skew_in_ms

def test_missing_token_returns_signed_out(default_options_with_secret_key):
    request = MockRequest(headers={})
    state = authenticate_request(request, default_options_with_secret_key)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.SESSION_TOKEN_MISSING

def test_missing_secret_key_returns_signed_out(session_token):
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(secret_key=None)
    state = authenticate_request(request, opts)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.SECRET_KEY_MISSING

def test_missing_jwt_key_returns_signed_out(session_token):
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(secret_key=None, jwt_key=None)
    state = authenticate_request(request, opts)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.SECRET_KEY_MISSING


@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_valid_v1_token(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["sub"] == "user_123"
    assert "org_permissions" not in state.payload
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_jwt_key_with_secret_key_passes_both_to_verify_token(mock_verify_token, session_token):
    # verify_token needs the secret key to fall back to the JWKS when jwt_key
    # cannot verify the token's algorithm (an RSA jwt_key and an ES256 token).
    mock_verify_token.return_value = {"sub": "user_123"}
    opts = AuthenticateRequestOptions(secret_key="test-secret", jwt_key="test-jwt-key")

    authenticate_request(MockRequest(headers=make_headers(auth_token=session_token)), opts)

    assert_verify_called_with(mock_verify_token, session_token, opts)

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_valid_v1_token_with_jwt_key(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "aud": "test-audience",
        "iss": "https://api.clerk.com",
        "org_id": "org_abc",
        "org_slug": "org-slug",
        "org_role": "owner",
        "org_permissions": ["org:admin:view", "org:reports:edit"],
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_jwt_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["sub"] == "user_123"

    assert_verify_called_with(mock_verify_token, session_token, default_options_with_jwt_key)

    auth_object = state.to_auth()
    assert auth_object is not None
    assert auth_object.user_id == "user_123"
    assert auth_object.org_id == "org_abc"
    assert auth_object.org_role == "owner"
    assert auth_object.org_permissions == ["org:admin:view", "org:reports:edit"]


@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_valid_v2_token_without_org(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "u:foo,u:bar",
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert "org_permissions" not in state.payload
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_valid_v2_token_without_org_with_jwt_key(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "u:foo,u:bar",
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_jwt_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert "org_permissions" not in state.payload
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_jwt_key)

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_valid_v2_token_with_org_permissions(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "o:admin,o:reports",
        "o": {
            "id": "org_abc",
            "slg": "org-slug",
            "rol": "owner",
            "per": "view,edit",
            "fpm": "1,2"
        },
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["org_id"] == "org_abc"
    assert state.payload["org_slug"] == "org-slug"
    assert state.payload["org_role"] == "owner"
    assert "org:admin:view" in state.payload["org_permissions"] or "org:reports:edit" in state.payload["org_permissions"]
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_valid_v2_token_with_org_permissions_with_jwt_key(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "o:admin,o:reports",
        "o": {
            "id": "org_abc",
            "slg": "org-slug",
            "rol": "owner",
            "per": "view,edit",
            "fpm": "1,2"
        },
        "aud": "test-audience",
        "iss": "https://api.clerk.com",
        "exp": 1716883200,
        "iat": 1716882200,
        "nbf": 1716882200,
        "azp": "https://example.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_jwt_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["org_id"] == "org_abc"
    assert state.payload["org_slug"] == "org-slug"
    assert state.payload["org_role"] == "owner"
    assert "org:admin:view" in state.payload["org_permissions"] or "org:reports:edit" in state.payload["org_permissions"]
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_jwt_key)

    auth_object = state.to_auth()
    assert auth_object is not None
    assert auth_object.exp == 1716883200
    assert auth_object.iat == 1716882200
    assert auth_object.nbf == 1716882200
    assert auth_object.azp == "https://example.com"
    assert auth_object.iss == "https://api.clerk.com"
    assert auth_object.sub == "user_123"
    assert auth_object.v == 2
    assert auth_object.org_id == "org_abc"
    assert auth_object.org_slug == "org-slug"
    assert auth_object.org_role == "owner"
    assert "org:admin:view" in auth_object.org_permissions
    assert "org:reports:edit" in auth_object.org_permissions



@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_token_verification_error_returns_signed_out(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.side_effect = TokenVerificationError(reason=TokenVerificationErrorReason.TOKEN_INVALID)

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = authenticate_request(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == TokenVerificationErrorReason.TOKEN_INVALID
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

def test_invalid_token_type_returns_signed_out(session_token):
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(
        secret_key="test-secret",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["machine_token"]  # Only accepts machine tokens
    )
    state = authenticate_request(request, opts)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.TOKEN_TYPE_NOT_SUPPORTED

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_if_no_token_type_is_passed_then_any_token_type_is_accepted(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "o:admin,o:reports",
        "o": {
            "id": "org_abc",
            "slg": "org-slug",
            "rol": "owner",
            "per": "view,edit",
            "fpm": "1,2"
        },
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(
        secret_key="test-secret",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
    )
    state = authenticate_request(request, opts)
    assert state.status == AuthStatus.SIGNED_IN
    assert state.token == session_token

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_oauth_machine_token(mock_verify_token):

    mock_verify_token.return_value = {
      "object": "clerk_idp_oauth_access_token",
      "id": "oat_0ef5a7a33d87ed87ee7954c845d80450",
      "client_id": "client_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "subject": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "scopes": [
        "read",
        "write"
      ],
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="oat_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["oauth_token"])
    state = authenticate_request(request, opts)
    assert state.is_authenticated
    assert state.token == "oat_0ef5a7a33d87ed87ee7954c845d80450"

    o_auth_machine_auth_object = state.to_auth()
    assert o_auth_machine_auth_object is not None
    assert o_auth_machine_auth_object.token_type.value == "oauth_token"
    assert o_auth_machine_auth_object.user_id == "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert o_auth_machine_auth_object.scopes == ["read", "write"]
    assert o_auth_machine_auth_object.client_id == "client_2xhFjEI5X2qWRvtV13BzSj8H6Dk"

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_api_key_machine_auth_token(mock_verify_token):
    mock_verify_token.return_value = {
      "object": "api_key",
      "id": "ak_3beecc9c60adb5f9b850e91a8ee1e992",
      "type": "api_key",
      "subject": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "name": "MY_SERVICE_API_KEY",
      "description": "This is my API Key",
      "claims": {
        "foo": "bar"
      },
      "scopes": [
        "read",
        "write"
      ],
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "last_used_at": 1716883200,
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="ak_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["api_key"])
    state = authenticate_request(request, opts)
    assert state.is_authenticated
    assert state.token == "ak_0ef5a7a33d87ed87ee7954c845d80450"
    api_key_machine_auth_object = state.to_auth()

    assert api_key_machine_auth_object is not None
    assert api_key_machine_auth_object.token_type.value == "api_key"
    assert api_key_machine_auth_object.id == "ak_3beecc9c60adb5f9b850e91a8ee1e992"
    assert api_key_machine_auth_object.user_id == "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert api_key_machine_auth_object.org_id == None
    assert api_key_machine_auth_object.name == "MY_SERVICE_API_KEY"
    assert api_key_machine_auth_object.claims == {"foo": "bar"}


@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_api_key_machine_auth_token_with_org_subject(mock_verify_token):
    """Test that API key with org_ prefixed subject maps to org_id, not user_id."""
    mock_verify_token.return_value = {
      "object": "api_key",
      "id": "ak_3beecc9c60adb5f9b850e91a8ee1e992",
      "type": "api_key",
      "subject": "org_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "name": "ORG_API_KEY",
      "description": "This is an org-level API Key",
      "claims": {
        "foo": "bar"
      },
      "scopes": [
        "read",
        "write"
      ],
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "last_used_at": 1716883200,
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="ak_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["api_key"])
    state = authenticate_request(request, opts)
    assert state.is_authenticated
    assert state.token == "ak_0ef5a7a33d87ed87ee7954c845d80450"
    api_key_machine_auth_object = state.to_auth()

    assert api_key_machine_auth_object is not None
    assert api_key_machine_auth_object.token_type.value == "api_key"
    assert api_key_machine_auth_object.id == "ak_3beecc9c60adb5f9b850e91a8ee1e992"
    assert api_key_machine_auth_object.user_id is None
    assert api_key_machine_auth_object.org_id == "org_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert api_key_machine_auth_object.name == "ORG_API_KEY"
    assert api_key_machine_auth_object.claims == {"foo": "bar"}


@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_m2m_machine_auth_token(mock_verify_token):
    mock_verify_token.return_value = {
      "object": "machine_to_machine_token",
      "id": "m2m_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "subject": "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "claims": {
        "important_metadata": "Some useful data"
      },
      "scopes": [
        "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
      ],
      "name": "MY_M2M_TOKEN",
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="m2m_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["machine_token"])
    state = authenticate_request(request, opts)
    assert state.is_authenticated
    assert state.token == "m2m_0ef5a7a33d87ed87ee7954c845d80450"
    m2m_machine_auth_object = state.to_auth()
    assert m2m_machine_auth_object is not None
    assert m2m_machine_auth_object.token_type.value == "machine_token"
    assert m2m_machine_auth_object.id == "m2m_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.machine_id == "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.client_id == None
    assert m2m_machine_auth_object.name == "MY_M2M_TOKEN"
    assert m2m_machine_auth_object.claims == {"important_metadata": "Some useful data"}
    assert m2m_machine_auth_object.scopes == [
        "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
    ]

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_m2m_machine_auth_token_with_secret_key(mock_verify_token):
    mock_verify_token.return_value = {
        "object": "machine_to_machine_token",
        "id": "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "subject": "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "claims": {
            "important_metadata": "Some useful data"
        },
        "scopes": [
            "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
            "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
        ],
        "name": "MY_M2M_TOKEN",
        "revoked": False,
        "revocation_reason": "Revoked by user",
        "expired": False,
        "expiration": 1716883200,
        "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "created_at": 1716883200,
        "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="mt_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key="some-secret-key",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["m2m_token"])
    state = authenticate_request(request, opts)
    assert state.is_authenticated
    assert state.token == "mt_0ef5a7a33d87ed87ee7954c845d80450"
    m2m_machine_auth_object = state.to_auth()
    assert m2m_machine_auth_object is not None
    assert m2m_machine_auth_object.token_type.value == "machine_token"
    assert m2m_machine_auth_object.id == "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.machine_id == "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.client_id == None
    assert m2m_machine_auth_object.name == "MY_M2M_TOKEN"
    assert m2m_machine_auth_object.claims == {"important_metadata": "Some useful data"}
    assert m2m_machine_auth_object.scopes == [
        "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
    ]

@patch("clerk_backend_api.security.authenticaterequest.verify_token", autospec=True)
def test_m2m_token_with_machine_secret_key(mock_verify_token):
    mock_verify_token.return_value = {
        "object": "machine_to_machine_token",
        "id": "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "subject": "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "claims": {
            "important_metadata": "Some useful data"
        },
        "scopes": [
            "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
            "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
        ],
        "name": "MY_M2M_TOKEN",
        "revoked": False,
        "revocation_reason": "Revoked by user",
        "expired": False,
        "expiration": 1716883200,
        "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "created_at": 1716883200,
        "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="mt_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        machine_secret_key="some-machine-secret-key",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["m2m_token"])
    state = authenticate_request(request, opts)
    assert state.is_authenticated
    assert state.token == "mt_0ef5a7a33d87ed87ee7954c845d80450"
    m2m_machine_auth_object = state.to_auth()
    assert m2m_machine_auth_object is not None
    assert m2m_machine_auth_object.token_type.value == "machine_token"
    assert m2m_machine_auth_object.id == "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.machine_id == "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk"


# --- Async tests ---

@pytest.mark.asyncio
async def test_async_missing_token_returns_signed_out(default_options_with_secret_key):
    request = MockRequest(headers={})
    state = await authenticate_request_async(request, default_options_with_secret_key)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.SESSION_TOKEN_MISSING

@pytest.mark.asyncio
async def test_async_missing_secret_key_returns_signed_out(session_token):
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(secret_key=None)
    state = await authenticate_request_async(request, opts)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.SECRET_KEY_MISSING

@pytest.mark.asyncio
async def test_async_missing_jwt_key_returns_signed_out(session_token):
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(secret_key=None, jwt_key=None)
    state = await authenticate_request_async(request, opts)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.SECRET_KEY_MISSING

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_valid_v1_token(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["sub"] == "user_123"
    assert "org_permissions" not in state.payload
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_valid_v1_token_with_jwt_key(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "aud": "test-audience",
        "iss": "https://api.clerk.com",
        "org_id": "org_abc",
        "org_slug": "org-slug",
        "org_role": "owner",
        "org_permissions": ["org:admin:view", "org:reports:edit"],
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_jwt_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["sub"] == "user_123"

    assert_verify_called_with(mock_verify_token, session_token, default_options_with_jwt_key)

    auth_object = state.to_auth()
    assert auth_object is not None
    assert auth_object.user_id == "user_123"
    assert auth_object.org_id == "org_abc"
    assert auth_object.org_role == "owner"
    assert auth_object.org_permissions == ["org:admin:view", "org:reports:edit"]

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_valid_v2_token_without_org(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "u:foo,u:bar",
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert "org_permissions" not in state.payload
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_valid_v2_token_with_org_permissions(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "o:admin,o:reports",
        "o": {
            "id": "org_abc",
            "slg": "org-slug",
            "rol": "owner",
            "per": "view,edit",
            "fpm": "1,2"
        },
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["org_id"] == "org_abc"
    assert state.payload["org_slug"] == "org-slug"
    assert state.payload["org_role"] == "owner"
    assert "org:admin:view" in state.payload["org_permissions"] or "org:reports:edit" in state.payload["org_permissions"]
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_token_verification_error_returns_signed_out(mock_verify_token, session_token, default_options_with_secret_key):
    mock_verify_token.side_effect = TokenVerificationError(reason=TokenVerificationErrorReason.TOKEN_INVALID)

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_secret_key)

    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == TokenVerificationErrorReason.TOKEN_INVALID
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_secret_key)

@pytest.mark.asyncio
async def test_async_invalid_token_type_returns_signed_out(session_token):
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(
        secret_key="test-secret",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["machine_token"]
    )
    state = await authenticate_request_async(request, opts)
    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.TOKEN_TYPE_NOT_SUPPORTED

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_valid_v2_token_without_org_with_jwt_key(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "u:foo,u:bar",
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_jwt_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert "org_permissions" not in state.payload
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_jwt_key)

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_valid_v2_token_with_org_permissions_with_jwt_key(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "o:admin,o:reports",
        "o": {
            "id": "org_abc",
            "slg": "org-slug",
            "rol": "owner",
            "per": "view,edit",
            "fpm": "1,2"
        },
        "aud": "test-audience",
        "iss": "https://api.clerk.com",
        "exp": 1716883200,
        "iat": 1716882200,
        "nbf": 1716882200,
        "azp": "https://example.com"
    }

    request = MockRequest(headers=make_headers(auth_token=session_token))
    state = await authenticate_request_async(request, default_options_with_jwt_key)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload["org_id"] == "org_abc"
    assert state.payload["org_slug"] == "org-slug"
    assert state.payload["org_role"] == "owner"
    assert "org:admin:view" in state.payload["org_permissions"] or "org:reports:edit" in state.payload["org_permissions"]
    assert_verify_called_with(mock_verify_token, session_token, default_options_with_jwt_key)

    auth_object = state.to_auth()
    assert auth_object is not None
    assert auth_object.exp == 1716883200
    assert auth_object.iat == 1716882200
    assert auth_object.nbf == 1716882200
    assert auth_object.azp == "https://example.com"
    assert auth_object.iss == "https://api.clerk.com"
    assert auth_object.sub == "user_123"
    assert auth_object.v == 2
    assert auth_object.org_id == "org_abc"
    assert auth_object.org_slug == "org-slug"
    assert auth_object.org_role == "owner"
    assert "org:admin:view" in auth_object.org_permissions
    assert "org:reports:edit" in auth_object.org_permissions

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_if_no_token_type_is_passed_then_any_token_type_is_accepted(mock_verify_token, session_token, default_options_with_jwt_key):
    mock_verify_token.return_value = {
        "sub": "user_123",
        "v": 2,
        "fea": "o:admin,o:reports",
        "o": {
            "id": "org_abc",
            "slg": "org-slug",
            "rol": "owner",
            "per": "view,edit",
            "fpm": "1,2"
        },
        "aud": "test-audience",
        "iss": "https://api.clerk.com"
    }
    request = MockRequest(headers=make_headers(auth_token=session_token))
    opts = AuthenticateRequestOptions(
        secret_key="test-secret",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
    )
    state = await authenticate_request_async(request, opts)
    assert state.status == AuthStatus.SIGNED_IN
    assert state.token == session_token

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_oauth_machine_token(mock_verify_token):
    mock_verify_token.return_value = {
      "object": "clerk_idp_oauth_access_token",
      "id": "oat_0ef5a7a33d87ed87ee7954c845d80450",
      "client_id": "client_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "subject": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "scopes": [
        "read",
        "write"
      ],
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="oat_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["oauth_token"])
    state = await authenticate_request_async(request, opts)
    assert state.is_authenticated
    assert state.token == "oat_0ef5a7a33d87ed87ee7954c845d80450"

    o_auth_machine_auth_object = state.to_auth()
    assert o_auth_machine_auth_object is not None
    assert o_auth_machine_auth_object.token_type.value == "oauth_token"
    assert o_auth_machine_auth_object.user_id == "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert o_auth_machine_auth_object.scopes == ["read", "write"]
    assert o_auth_machine_auth_object.client_id == "client_2xhFjEI5X2qWRvtV13BzSj8H6Dk"

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_api_key_machine_auth_token(mock_verify_token):
    mock_verify_token.return_value = {
      "object": "api_key",
      "id": "ak_3beecc9c60adb5f9b850e91a8ee1e992",
      "type": "api_key",
      "subject": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "name": "MY_SERVICE_API_KEY",
      "description": "This is my API Key",
      "claims": {
        "foo": "bar"
      },
      "scopes": [
        "read",
        "write"
      ],
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "last_used_at": 1716883200,
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="ak_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["api_key"])
    state = await authenticate_request_async(request, opts)
    assert state.is_authenticated
    assert state.token == "ak_0ef5a7a33d87ed87ee7954c845d80450"
    api_key_machine_auth_object = state.to_auth()

    assert api_key_machine_auth_object is not None
    assert api_key_machine_auth_object.token_type.value == "api_key"
    assert api_key_machine_auth_object.id == "ak_3beecc9c60adb5f9b850e91a8ee1e992"
    assert api_key_machine_auth_object.user_id == "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert api_key_machine_auth_object.org_id == None
    assert api_key_machine_auth_object.name == "MY_SERVICE_API_KEY"
    assert api_key_machine_auth_object.claims == {"foo": "bar"}

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_api_key_machine_auth_token_with_org_subject(mock_verify_token):
    """Test that API key with org_ prefixed subject maps to org_id, not user_id."""
    mock_verify_token.return_value = {
      "object": "api_key",
      "id": "ak_3beecc9c60adb5f9b850e91a8ee1e992",
      "type": "api_key",
      "subject": "org_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "name": "ORG_API_KEY",
      "description": "This is an org-level API Key",
      "claims": {
        "foo": "bar"
      },
      "scopes": [
        "read",
        "write"
      ],
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "last_used_at": 1716883200,
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="ak_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["api_key"])
    state = await authenticate_request_async(request, opts)
    assert state.is_authenticated
    assert state.token == "ak_0ef5a7a33d87ed87ee7954c845d80450"
    api_key_machine_auth_object = state.to_auth()

    assert api_key_machine_auth_object is not None
    assert api_key_machine_auth_object.token_type.value == "api_key"
    assert api_key_machine_auth_object.id == "ak_3beecc9c60adb5f9b850e91a8ee1e992"
    assert api_key_machine_auth_object.user_id is None
    assert api_key_machine_auth_object.org_id == "org_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert api_key_machine_auth_object.name == "ORG_API_KEY"
    assert api_key_machine_auth_object.claims == {"foo": "bar"}

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_m2m_machine_auth_token(mock_verify_token):
    mock_verify_token.return_value = {
      "object": "machine_to_machine_token",
      "id": "m2m_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "subject": "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "claims": {
        "important_metadata": "Some useful data"
      },
      "scopes": [
        "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
      ],
      "name": "MY_M2M_TOKEN",
      "revoked": False,
      "revocation_reason": "Revoked by user",
      "expired": False,
      "expiration": 1716883200,
      "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
      "created_at": 1716883200,
      "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="m2m_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["machine_token"])
    state = await authenticate_request_async(request, opts)
    assert state.is_authenticated
    assert state.token == "m2m_0ef5a7a33d87ed87ee7954c845d80450"
    m2m_machine_auth_object = state.to_auth()
    assert m2m_machine_auth_object is not None
    assert m2m_machine_auth_object.token_type.value == "machine_token"
    assert m2m_machine_auth_object.id == "m2m_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.machine_id == "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.client_id == None
    assert m2m_machine_auth_object.name == "MY_M2M_TOKEN"
    assert m2m_machine_auth_object.claims == {"important_metadata": "Some useful data"}
    assert m2m_machine_auth_object.scopes == [
        "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
    ]

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_m2m_machine_auth_token_with_secret_key(mock_verify_token):
    mock_verify_token.return_value = {
        "object": "machine_to_machine_token",
        "id": "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "subject": "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "claims": {
            "important_metadata": "Some useful data"
        },
        "scopes": [
            "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
            "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
        ],
        "name": "MY_M2M_TOKEN",
        "revoked": False,
        "revocation_reason": "Revoked by user",
        "expired": False,
        "expiration": 1716883200,
        "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "created_at": 1716883200,
        "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="mt_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key="some-secret-key",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["m2m_token"])
    state = await authenticate_request_async(request, opts)
    assert state.is_authenticated
    assert state.token == "mt_0ef5a7a33d87ed87ee7954c845d80450"
    m2m_machine_auth_object = state.to_auth()
    assert m2m_machine_auth_object is not None
    assert m2m_machine_auth_object.token_type.value == "machine_token"
    assert m2m_machine_auth_object.id == "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.machine_id == "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.client_id == None
    assert m2m_machine_auth_object.name == "MY_M2M_TOKEN"
    assert m2m_machine_auth_object.claims == {"important_metadata": "Some useful data"}
    assert m2m_machine_auth_object.scopes == [
        "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
    ]

@pytest.mark.asyncio
@patch("clerk_backend_api.security.authenticaterequest.verify_token_async", new_callable=AsyncMock)
async def test_async_m2m_token_with_machine_secret_key(mock_verify_token):
    mock_verify_token.return_value = {
        "object": "machine_to_machine_token",
        "id": "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "subject": "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "claims": {
            "important_metadata": "Some useful data"
        },
        "scopes": [
            "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
            "mch_2yGkLpQ7Y3rXSwtU24CzTk9I7Em"
        ],
        "name": "MY_M2M_TOKEN",
        "revoked": False,
        "revocation_reason": "Revoked by user",
        "expired": False,
        "expiration": 1716883200,
        "created_by": "user_2xhFjEI5X2qWRvtV13BzSj8H6Dk",
        "created_at": 1716883200,
        "updated_at": 1716883200
    }

    request = MockRequest(headers=make_headers(auth_token="mt_0ef5a7a33d87ed87ee7954c845d80450"))
    opts = AuthenticateRequestOptions(
        secret_key=None,
        machine_secret_key="some-machine-secret-key",
        jwt_key=None,
        audience="test-audience",
        authorized_parties=["https://example.com"],
        clock_skew_in_ms=5000,
        accepts_token=["m2m_token"])
    state = await authenticate_request_async(request, opts)
    assert state.is_authenticated
    assert state.token == "mt_0ef5a7a33d87ed87ee7954c845d80450"
    m2m_machine_auth_object = state.to_auth()
    assert m2m_machine_auth_object is not None
    assert m2m_machine_auth_object.token_type.value == "machine_token"
    assert m2m_machine_auth_object.id == "mt_2xhFjEI5X2qWRvtV13BzSj8H6Dk"
    assert m2m_machine_auth_object.machine_id == "mch_2xhFjEI5X2qWRvtV13BzSj8H6Dk"


@pytest.mark.parametrize('mode', ['sync', 'async'])
def test_rsa_jwt_key_with_secret_key_signs_in_es256_token_through_jwks(mode):
    # GIVEN an app pinned to the instance's RSA PEM, with a secret key, after
    # the instance started signing session tokens with ES256
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    ec_key = ec.generate_private_key(ec.SECP256R1())
    kid = 'ins_e2e:ik_e2e'
    ec_jwk = json.loads(ECAlgorithm.to_jwk(ec_key.public_key()))
    ec_jwk.update({'kid': kid, 'alg': 'ES256', 'use': 'sig'})
    rsa_pem = rsa_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode('utf-8')
    token = jwt.encode(
        {'sub': 'user_123', 'exp': int(time.time()) + 60, 'azp': 'https://example.com'},
        ec_key, algorithm='ES256', headers={'kid': kid, 'cat': TokenCategory.SESSION_TOKEN.value},
    )
    opts = AuthenticateRequestOptions(
        # Unique so the module-level JWKS cache starts empty for this test.
        secret_key=f'sk_test_{uuid.uuid4().hex}',
        jwt_key=rsa_pem,
        authorized_parties=['https://example.com'],
    )
    request = MockRequest(headers=make_headers(auth_token=token))
    jwks_response = httpx.Response(200, json={'keys': [ec_jwk]})

    # WHEN the request is authenticated, with only the JWKS HTTP call stubbed
    if mode == 'sync':
        with patch('httpx.Client.get', return_value=jwks_response) as get:
            state = authenticate_request(request, opts)
    else:
        with patch('httpx.AsyncClient.get', new_callable=AsyncMock, return_value=jwks_response) as get:
            state = asyncio.run(authenticate_request_async(request, opts))

    # THEN the token verifies against the JWKS EC key
    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload is not None and state.payload['sub'] == 'user_123'
    get.assert_called_once()


def _authenticate(mode, request, opts, jwks_response):
    with patch('httpx.Client.get', return_value=jwks_response) as get, \
            patch('httpx.AsyncClient.get', new_callable=AsyncMock, return_value=jwks_response) as get_async:
        if mode == 'sync':
            state = authenticate_request(request, opts)
        else:
            state = asyncio.run(authenticate_request_async(request, opts))
    return state, get.call_count + get_async.call_count


def _authenticate_with_category(mode, cat, pinned=False, cookie=False, claims=None):
    ec_key = ec.derive_private_key(1, ec.SECP256R1())
    kid = 'ins_cat:ik_cat'
    ec_jwk = json.loads(ECAlgorithm.to_jwk(ec_key.public_key()))
    ec_jwk.update({'kid': kid, 'alg': 'ES256', 'use': 'sig'})
    headers = {'kid': kid} if cat is None else {'kid': kid, 'cat': cat}
    if claims is None:
        claims = {'sub': 'user_123', 'exp': int(time.time()) + 60}
    token = jwt.encode(claims, ec_key, algorithm='ES256', headers=headers)
    if pinned:
        pem = ec_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode('utf-8')
        opts = AuthenticateRequestOptions(jwt_key=pem)
    else:
        opts = AuthenticateRequestOptions(secret_key=f'sk_test_{uuid.uuid4().hex}')
    request = MockRequest(headers=make_headers(cookie=f'__session={token}') if cookie else make_headers(auth_token=token))
    return _authenticate(mode, request, opts, httpx.Response(200, json={'keys': [ec_jwk]}))


_TRANSPORTS = pytest.mark.parametrize('pinned, cookie', [(False, False), (True, False), (False, True)],
                                      ids=['jwks', 'pem', 'cookie'])


@pytest.mark.parametrize('mode', ['sync', 'async'])
@_TRANSPORTS
def test_session_token_category_signs_in(mode, pinned, cookie):
    state, network_calls = _authenticate_with_category(mode, TokenCategory.SESSION_TOKEN.value, pinned, cookie)

    assert state.status == AuthStatus.SIGNED_IN
    assert state.payload is not None and state.payload['sub'] == 'user_123'
    assert network_calls == (0 if pinned else 1)


@pytest.mark.parametrize('mode', ['sync', 'async'])
@_TRANSPORTS
@pytest.mark.parametrize('cat', [None, TokenCategory.JWT_TEMPLATE.value, 'cl_B7d4PD333AAA', 'cl_B7d4PD444AAA',
                                 111, [TokenCategory.SESSION_TOKEN.value]],
                         ids=['absent', 'jwt_template', 'm2m', 'id_token', 'number', 'list'])
def test_non_session_token_category_is_signed_out(mode, pinned, cookie, cat):
    state, network_calls = _authenticate_with_category(mode, cat, pinned, cookie)

    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == AuthErrorReason.TOKEN_TYPE_MISMATCH
    assert network_calls == 0


@pytest.mark.parametrize('mode', ['sync', 'async'])
@_TRANSPORTS
def test_handshake_token_is_signed_out(mode, pinned, cookie):
    state, _ = _authenticate_with_category(mode, TokenCategory.SESSION_TOKEN.value, pinned, cookie,
                                           claims={'handshake': ['__session=; Max-Age=0']})

    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == TokenVerificationErrorReason.TOKEN_INVALID


@pytest.mark.parametrize('mode', ['sync', 'async'])
@pytest.mark.parametrize('token', ['not-a-jwt', 'a.b.c', 'W10.e30.'],
                         ids=['no_segments', 'bad_base64', 'array_header'])
def test_malformed_token_is_signed_out(mode, token):
    request = MockRequest(headers=make_headers(auth_token=token))
    opts = AuthenticateRequestOptions(secret_key=f'sk_test_{uuid.uuid4().hex}')

    state, network_calls = _authenticate(mode, request, opts, httpx.Response(200, json={'keys': []}))

    assert state.status == AuthStatus.SIGNED_OUT
    assert state.reason == TokenVerificationErrorReason.TOKEN_INVALID
    assert network_calls == 0
