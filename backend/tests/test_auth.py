from collections.abc import AsyncIterator

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password, verify_password
from app.core.security.tokens import API_SCOPE, create_access_token, create_password_change_token
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


async def test_initial_password_change_persists_hash_and_invalidates_token(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    initial_password = "Initial password 2026"
    user = User(
        username="first-change",
        email="first-change@example.test",
        password_hash=hash_password(initial_password),
    )
    async_mysql_session.add(user)
    await async_mysql_session.flush()
    assert user.must_change_password is True
    token = create_password_change_token(user.id, user.token_version, settings)

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as client:
                response = await client.post(
                    "/api/v1/auth/change-password",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"new_password": "New password 2026!"},
                )
                replay = await client.post(
                    "/api/v1/auth/change-password",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"new_password": "Another password 2026!"},
                )
    finally:
        application.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "must_change_password": False,
        "relogin_required": True,
    }
    assert replay.status_code == 401
    assert replay.headers["www-authenticate"] == "Bearer"

    saved_user = await async_mysql_session.scalar(
        select(User).where(User.id == user.id),
    )
    assert saved_user is not None
    assert saved_user.must_change_password is False
    assert saved_user.token_version == 1
    assert saved_user.password_hash != "New password 2026!"
    assert verify_password("New password 2026!", saved_user.password_hash)


async def test_user_password_change_and_admin_reset_invalidate_tokens(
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
    admin = User(
        username="password-admin",
        email="password-admin@example.test",
        password_hash=hash_password("Initial admin password"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["admin"])],
    )
    user = User(
        username="password-user",
        email="password-user@example.test",
        password_hash=hash_password("Initial user password"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    async_mysql_session.add_all([admin, user])
    await async_mysql_session.flush()
    admin_token = create_access_token(admin.id, admin.token_version, settings, scope=API_SCOPE)
    old_user_token = create_access_token(user.id, user.token_version, settings, scope=API_SCOPE)
    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                wrong_old_password = await client.post(
                    "/api/v1/auth/password",
                    headers={"Authorization": f"Bearer {old_user_token}"},
                    json={
                        "old_password": "Wrong user password",
                        "new_password": "Changed user password 2026!",
                    },
                )
                changed = await client.post(
                    "/api/v1/auth/password",
                    headers={"Authorization": f"Bearer {old_user_token}"},
                    json={
                        "old_password": "Initial user password",
                        "new_password": "Changed user password 2026!",
                    },
                )
                stale_after_change = await client.get(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {old_user_token}"},
                )
                reset = await client.post(
                    f"/api/v1/users/{user.id}/password-reset",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"temporary_password": "Temporary reset password 2026!"},
                )
                stale_after_reset = await client.get(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {old_user_token}"},
                )
    finally:
        application.dependency_overrides.clear()

    await async_mysql_session.refresh(user)
    assert wrong_old_password.status_code == 401
    assert changed.status_code == 200
    assert stale_after_change.status_code == 401
    assert reset.status_code == 200
    assert "temporary_password" not in reset.text
    assert stale_after_reset.status_code == 401
    assert user.must_change_password is True
    assert user.token_version == 2
    assert verify_password("Temporary reset password 2026!", user.password_hash)
