from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import PROJECT_ROOT, Settings, load_settings
from app.core.errors import AuthenticationError
from app.core.security.passwords import hash_password
from app.core.security.tokens import (
    API_SCOPE,
    PASSWORD_CHANGE_SCOPE,
    TOKEN_AUDIENCE,
    TOKEN_ISSUER,
    create_access_token,
    decode_access_token,
)
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


def test_decode_access_token_rejects_invalid_tokens() -> None:
    settings = load_settings(PROJECT_ROOT / ".env.example")
    secret = settings.jwt_secret_key.get_secret_value()
    now = datetime.now(UTC)

    expired = create_access_token(
        1,
        0,
        settings,
        scope=API_SCOPE,
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(expired, settings)

    valid = create_access_token(1, 0, settings, scope=API_SCOPE)
    with pytest.raises(AuthenticationError):
        decode_access_token(f"{valid}tampered", settings)

    wrong_key_settings = settings.model_copy(
        update={"jwt_secret_key": SecretStr("another-secret-key-at-least-32-characters")},
    )
    wrong_sig = create_access_token(1, 0, wrong_key_settings, scope=API_SCOPE)
    with pytest.raises(AuthenticationError):
        decode_access_token(wrong_sig, settings)

    wrong_aud = jwt.encode(
        {
            "sub": "1",
            "ver": 0,
            "scope": API_SCOPE,
            "iss": TOKEN_ISSUER,
            "aud": "other-service",
            "iat": now,
            "exp": now + timedelta(minutes=10),
            "jti": "test-jti-1",
        },
        secret,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(wrong_aud, settings)

    wrong_iss = jwt.encode(
        {
            "sub": "1",
            "ver": 0,
            "scope": API_SCOPE,
            "iss": "OtherIssuer",
            "aud": TOKEN_AUDIENCE,
            "iat": now,
            "exp": now + timedelta(minutes=10),
            "jti": "test-jti-2",
        },
        secret,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(wrong_iss, settings)

    bad_sub = jwt.encode(
        {
            "sub": "0",
            "ver": 0,
            "scope": API_SCOPE,
            "iss": TOKEN_ISSUER,
            "aud": TOKEN_AUDIENCE,
            "iat": now,
            "exp": now + timedelta(minutes=10),
            "jti": "test-jti-3",
        },
        secret,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(bad_sub, settings)

    bool_ver = jwt.encode(
        {
            "sub": "1",
            "ver": True,
            "scope": API_SCOPE,
            "iss": TOKEN_ISSUER,
            "aud": TOKEN_AUDIENCE,
            "iat": now,
            "exp": now + timedelta(minutes=10),
            "jti": "test-jti-4",
        },
        secret,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(bool_ver, settings)


async def test_login_and_jwt_negative_paths(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    roles = [
        Role(code=code, name=name, description=description)
        for code, (name, description) in BUILTIN_ROLE_DETAILS.items()
    ]
    async_mysql_session.add_all(roles)
    await async_mysql_session.flush()
    role_map = {role.code: role for role in roles}

    active_user = User(
        username="login-user",
        email="login-user@example.com",
        password_hash=hash_password("ValidLoginPassword2026!"),
        is_active=True,
        must_change_password=False,
        token_version=2,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    first_login_user = User(
        username="first-login-user",
        email="first-login@example.com",
        password_hash=hash_password("InitialLoginPassword2026!"),
        is_active=True,
        must_change_password=True,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    inactive_user = User(
        username="disabled-login-user",
        email="disabled-login@example.com",
        password_hash=hash_password("DisabledLoginPassword2026!"),
        is_active=False,
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    async_mysql_session.add_all([active_user, first_login_user, inactive_user])
    await async_mysql_session.flush()
    active_user_id = active_user.id

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                by_username = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "login-user",
                        "password": "ValidLoginPassword2026!",
                    },
                )
                by_email = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "login-user@example.com",
                        "password": "ValidLoginPassword2026!",
                    },
                )
                first_login = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "first-login-user",
                        "password": "InitialLoginPassword2026!",
                    },
                )
                wrong_password = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "login-user",
                        "password": "WrongPassword2026!",
                    },
                )
                unknown_user = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "nobody@example.com",
                        "password": "ValidLoginPassword2026!",
                    },
                )
                disabled_login = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "disabled-login-user",
                        "password": "DisabledLoginPassword2026!",
                    },
                )

                token = by_username.json()["access_token"]
                me_ok = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {token}"},
                )

                expired_token = create_access_token(
                    active_user_id,
                    2,
                    settings,
                    scope=API_SCOPE,
                    expires_delta=timedelta(seconds=-10),
                )
                me_expired = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {expired_token}"},
                )
                me_tampered = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {token}x"},
                )
                wrong_aud_token = jwt.encode(
                    {
                        "sub": str(active_user_id),
                        "ver": 2,
                        "scope": API_SCOPE,
                        "iss": TOKEN_ISSUER,
                        "aud": "wrong-audience",
                        "iat": datetime.now(UTC),
                        "exp": datetime.now(UTC) + timedelta(minutes=10),
                        "jti": "wrong-aud-jti",
                    },
                    settings.jwt_secret_key.get_secret_value(),
                    algorithm=settings.jwt_algorithm,
                )
                me_wrong_aud = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {wrong_aud_token}"},
                )
                stale_version_token = create_access_token(
                    active_user_id,
                    1,
                    settings,
                    scope=API_SCOPE,
                )
                me_stale_version = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {stale_version_token}"},
                )
                me_missing_auth = await client.get("/api/v1/auth/me")
                me_first_change_scope = await client.get(
                    "/api/v1/auth/me",
                    headers={
                        "Authorization": f"Bearer {first_login.json()['access_token']}",
                    },
                )
    finally:
        application.dependency_overrides.clear()

    assert by_username.status_code == 200
    assert by_email.status_code == 200
    body = by_username.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.access_token_expire_minutes * 60
    assert body["must_change_password"] is False

    raw_payload = jwt.decode(
        body["access_token"],
        settings.jwt_secret_key.get_secret_value(),
        algorithms=[settings.jwt_algorithm],
        audience=TOKEN_AUDIENCE,
        issuer=TOKEN_ISSUER,
    )
    assert raw_payload["sub"] == str(active_user_id)
    assert raw_payload["ver"] == 2
    assert raw_payload["scope"] == API_SCOPE
    assert "roles" not in raw_payload

    assert first_login.status_code == 200
    assert first_login.json()["must_change_password"] is True
    first_claims = decode_access_token(first_login.json()["access_token"], settings)
    assert first_claims.scope == PASSWORD_CHANGE_SCOPE

    for failed in (wrong_password, unknown_user, disabled_login):
        assert failed.status_code == 401
        assert failed.headers["www-authenticate"] == "Bearer"
        assert failed.json() == wrong_password.json()

    assert me_ok.status_code == 200
    me_body = me_ok.json()
    assert me_body["username"] == "login-user"
    assert me_body["roles"] == ["employee"]
    assert me_body["last_login_at"] is not None
    assert me_body["last_login_at"].endswith("Z")
    assert "password_hash" not in me_body
    assert "token_version" not in me_body

    for rejected in (
        me_expired,
        me_tampered,
        me_wrong_aud,
        me_stale_version,
        me_missing_auth,
    ):
        assert rejected.status_code == 401
        assert rejected.headers["www-authenticate"] == "Bearer"
        assert rejected.json()["error"]["code"] == "AUTHENTICATION_FAILED"

    assert me_first_change_scope.status_code == 403
    assert me_first_change_scope.json()["error"]["code"] == "AUTHORIZATION_DENIED"
