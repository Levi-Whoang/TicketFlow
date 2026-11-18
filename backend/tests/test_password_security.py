import pytest

from app.config import PROJECT_ROOT, load_settings
from app.core.errors import AuthenticationError, AuthorizationError
from app.core.security.passwords import hash_password, verify_password
from app.core.security.scopes import API_SCOPE, enforce_user_scope
from app.core.security.tokens import (
    PASSWORD_CHANGE_SCOPE,
    create_password_change_token,
    decode_password_change_token,
)


def test_password_hash_is_not_plaintext_and_verifies() -> None:
    password = "Correct horse battery staple"
    password_hash = hash_password(password)

    assert password_hash != password
    assert password_hash.startswith("$argon2id$")
    assert verify_password(password, password_hash) is True
    assert verify_password("wrong password", password_hash) is False
    assert verify_password(password, "not-a-password-hash") is False


def test_password_hash_rejects_out_of_policy_lengths() -> None:
    with pytest.raises(ValueError, match="12 到 128"):
        hash_password("too-short")
    with pytest.raises(ValueError, match="12 到 128"):
        hash_password("x" * 129)


def test_password_change_token_contains_user_and_scope_claims() -> None:
    settings = load_settings(PROJECT_ROOT / ".env.example")
    token = create_password_change_token(42, 3, settings)

    claims = decode_password_change_token(token, settings)
    assert claims.user_id == 42
    assert claims.token_version == 3


def test_password_change_token_rejects_tampering() -> None:
    settings = load_settings(PROJECT_ROOT / ".env.example")
    token = create_password_change_token(42, 3, settings)

    with pytest.raises(AuthenticationError):
        decode_password_change_token(f"{token}x", settings)


def test_initial_password_change_token_is_limited_to_change_endpoint() -> None:
    enforce_user_scope(
        must_change_password=True,
        token_scope=PASSWORD_CHANGE_SCOPE,
        endpoint_scope=PASSWORD_CHANGE_SCOPE,
    )

    with pytest.raises(AuthorizationError):
        enforce_user_scope(
            must_change_password=True,
            token_scope=PASSWORD_CHANGE_SCOPE,
            endpoint_scope=API_SCOPE,
        )
    with pytest.raises(AuthorizationError):
        enforce_user_scope(
            must_change_password=True,
            token_scope=API_SCOPE,
            endpoint_scope=API_SCOPE,
        )
    with pytest.raises(AuthorizationError):
        enforce_user_scope(
            must_change_password=False,
            token_scope=PASSWORD_CHANGE_SCOPE,
            endpoint_scope=API_SCOPE,
        )

    enforce_user_scope(
        must_change_password=False,
        token_scope=API_SCOPE,
        endpoint_scope=API_SCOPE,
    )
