from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_employee_user, get_technician_user
from app.api.deps.database import get_async_session
from app.config import Settings
from app.infrastructure.seed import run_seed
from app.main import create_app
from app.models import User


async def test_openapi_exposes_auth_routes_and_bearer_scheme(
    mysql_test_settings: Settings,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            docs = await client.get("/docs")
            openapi = await client.get("/openapi.json")

    assert docs.status_code == 200
    assert openapi.status_code == 200
    spec = openapi.json()

    security_schemes = spec["components"]["securitySchemes"]
    assert "HTTPBearer" in security_schemes
    assert security_schemes["HTTPBearer"]["type"] == "http"
    assert security_schemes["HTTPBearer"]["scheme"] == "bearer"

    paths = spec["paths"]
    assert "post" in paths["/api/v1/auth/login"]
    assert "get" in paths["/api/v1/auth/me"]
    assert "post" in paths["/api/v1/auth/change-password"]
    assert "post" in paths["/api/v1/auth/password"]
    assert "post" in paths["/api/v1/users"]
    assert "security" not in paths["/api/v1/auth/login"]["post"]
    assert {"HTTPBearer": []} in paths["/api/v1/auth/me"]["get"]["security"]
    assert {"HTTPBearer": []} in paths["/api/v1/auth/change-password"]["post"]["security"]
    assert {"HTTPBearer": []} in paths["/api/v1/users"]["post"]["security"]


async def test_full_admin_provision_first_login_password_change_and_role_access(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "demo_seed_enabled": True,
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    seed_summary = run_seed(settings)
    assert seed_summary.users_created == 5

    application = create_app(settings)

    @application.get("/_test/e2e/employee")
    async def employee_endpoint(
        user: Annotated[User, Depends(get_employee_user)],
    ) -> dict[str, str]:
        return {"username": user.username}

    @application.get("/_test/e2e/technician")
    async def technician_endpoint(
        user: Annotated[User, Depends(get_technician_user)],
    ) -> dict[str, str]:
        return {"username": user.username}

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Seed 管理员登录并查看当前用户
                admin_login = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": settings.seed_admin_username,
                        "password": settings.seed_admin_password.get_secret_value(),
                    },
                )
                assert admin_login.status_code == 200
                admin_headers = {
                    "Authorization": f"Bearer {admin_login.json()['access_token']}",
                }
                admin_me = await client.get("/api/v1/auth/me", headers=admin_headers)
                assert admin_me.status_code == 200
                assert admin_me.json()["roles"] == ["admin", "employee"]

                # 2. 管理员创建新技术员账号
                created = await client.post(
                    "/api/v1/users",
                    headers=admin_headers,
                    json={
                        "username": "new-field-tech",
                        "email": "new-field-tech@ticketflow.com",
                        "initial_password": "InitialTechPassword2026!",
                        "role_code": "technician",
                    },
                )
                assert created.status_code == 201
                assert created.json()["must_change_password"] is True
                assert created.json()["roles"] == ["employee", "technician"]

                # 3. 首次登录获得 password_change 令牌，被禁止访问 /auth/me 与角色接口
                first_login = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "new-field-tech@ticketflow.com",
                        "password": "InitialTechPassword2026!",
                    },
                )
                assert first_login.status_code == 200
                assert first_login.json()["must_change_password"] is True
                first_headers = {
                    "Authorization": f"Bearer {first_login.json()['access_token']}",
                }
                assert (
                    await client.get("/api/v1/auth/me", headers=first_headers)
                ).status_code == 403
                assert (
                    await client.get("/_test/e2e/technician", headers=first_headers)
                ).status_code == 403

                # 4. 完成首次改密；旧改密令牌立即失效
                changed = await client.post(
                    "/api/v1/auth/change-password",
                    headers=first_headers,
                    json={"new_password": "PersonalTechPassword2026!"},
                )
                assert changed.status_code == 200
                assert changed.json() == {
                    "must_change_password": False,
                    "relogin_required": True,
                }
                assert (
                    await client.post(
                        "/api/v1/auth/change-password",
                        headers=first_headers,
                        json={"new_password": "AnotherTechPassword2026!"},
                    )
                ).status_code == 401

                # 5. 使用新密码重新登录获得常规 API 令牌，并验证角色访问边界
                relogin = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": "new-field-tech",
                        "password": "PersonalTechPassword2026!",
                    },
                )
                assert relogin.status_code == 200
                assert relogin.json()["must_change_password"] is False
                tech_headers = {
                    "Authorization": f"Bearer {relogin.json()['access_token']}",
                }

                tech_me = await client.get("/api/v1/auth/me", headers=tech_headers)
                assert tech_me.status_code == 200
                assert tech_me.json()["username"] == "new-field-tech"
                assert tech_me.json()["roles"] == ["employee", "technician"]
                assert (
                    await client.get("/_test/e2e/employee", headers=tech_headers)
                ).status_code == 200
                assert (
                    await client.get("/_test/e2e/technician", headers=tech_headers)
                ).status_code == 200
                assert (await client.get("/api/v1/users", headers=tech_headers)).status_code == 403
    finally:
        application.dependency_overrides.clear()
