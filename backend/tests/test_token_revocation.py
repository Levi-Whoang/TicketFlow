from collections.abc import AsyncIterator

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


async def test_old_jwt_revoked_after_disable_password_change_and_reset(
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
        username="revoke-admin",
        email="revoke-admin@example.com",
        password_hash=hash_password("AdminRevokePass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["admin"]),
        ],
    )
    target = User(
        username="revoke-target",
        email="revoke-target@example.com",
        password_hash=hash_password("TargetPass1-2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    async_mysql_session.add_all([admin, target])
    await async_mysql_session.flush()
    target_id = target.id

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                admin_login = await client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "revoke-admin", "password": "AdminRevokePass2026!"},
                )
                assert admin_login.status_code == 200
                admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

                # 1) 停用后旧 JWT 失效，重新启用后旧 JWT 仍不可恢复，重新登录有效
                login1 = await client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "revoke-target", "password": "TargetPass1-2026!"},
                )
                assert login1.status_code == 200
                token1 = login1.json()["access_token"]
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token1}"},
                    )
                ).status_code == 200

                assert (
                    await client.patch(
                        f"/api/v1/users/{target_id}/status",
                        headers=admin_headers,
                        json={"is_active": False},
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token1}"},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/auth/login",
                        json={"identifier": "revoke-target", "password": "TargetPass1-2026!"},
                    )
                ).status_code == 401

                assert (
                    await client.patch(
                        f"/api/v1/users/{target_id}/status",
                        headers=admin_headers,
                        json={"is_active": True},
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token1}"},
                    )
                ).status_code == 401

                login2 = await client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "revoke-target", "password": "TargetPass1-2026!"},
                )
                assert login2.status_code == 200
                token2 = login2.json()["access_token"]
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token2}"},
                    )
                ).status_code == 200

                # 2) 用户改密后旧 JWT 失效，重新登录有效
                assert (
                    await client.post(
                        "/api/v1/auth/password",
                        headers={"Authorization": f"Bearer {token2}"},
                        json={
                            "old_password": "TargetPass1-2026!",
                            "new_password": "TargetPass2-2026!",
                        },
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token2}"},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/auth/login",
                        json={"identifier": "revoke-target", "password": "TargetPass1-2026!"},
                    )
                ).status_code == 401

                login3 = await client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "revoke-target", "password": "TargetPass2-2026!"},
                )
                assert login3.status_code == 200
                token3 = login3.json()["access_token"]
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token3}"},
                    )
                ).status_code == 200

                # 3) 管理员重置密码后旧 JWT 失效，临时密码必须先首次改密再重新登录
                assert (
                    await client.post(
                        f"/api/v1/users/{target_id}/password-reset",
                        headers=admin_headers,
                        json={"temporary_password": "TargetTempPass3-2026!"},
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {token3}"},
                    )
                ).status_code == 401

                temp_login = await client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "revoke-target", "password": "TargetTempPass3-2026!"},
                )
                assert temp_login.status_code == 200
                assert temp_login.json()["must_change_password"] is True
                temp_token = temp_login.json()["access_token"]
                assert (
                    await client.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {temp_token}"},
                    )
                ).status_code == 403

                assert (
                    await client.post(
                        "/api/v1/auth/change-password",
                        headers={"Authorization": f"Bearer {temp_token}"},
                        json={"new_password": "TargetFinalPass4-2026!"},
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        "/api/v1/auth/change-password",
                        headers={"Authorization": f"Bearer {temp_token}"},
                        json={"new_password": "TargetFinalPass5-2026!"},
                    )
                ).status_code == 401

                final_login = await client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "revoke-target", "password": "TargetFinalPass4-2026!"},
                )
                assert final_login.status_code == 200
                assert final_login.json()["must_change_password"] is False
                final_me = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {final_login.json()['access_token']}"},
                )
                assert final_me.status_code == 200
                assert final_me.json()["must_change_password"] is False
    finally:
        application.dependency_overrides.clear()
