from collections.abc import AsyncIterator

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


async def test_disabling_user_revokes_tokens_after_reenable(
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
    roles_by_code = {role.code: role for role in roles}

    admin = User(
        username="status-admin",
        email="status-admin@example.test",
        password_hash=hash_password("Initial admin password"),
        must_change_password=False,
        user_roles=[UserRole(role=roles_by_code["admin"])],
    )
    employee = User(
        username="status-employee",
        email="status-employee@example.test",
        password_hash=hash_password("Initial employee password"),
        must_change_password=False,
        user_roles=[UserRole(role=roles_by_code["employee"])],
    )
    async_mysql_session.add_all([admin, employee])
    await async_mysql_session.flush()
    admin_token = create_access_token(
        admin.id,
        admin.token_version,
        settings,
        scope=API_SCOPE,
    )
    old_employee_token = create_access_token(
        employee.id,
        employee.token_version,
        settings,
        scope=API_SCOPE,
    )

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
                employee_headers = {
                    "Authorization": f"Bearer {old_employee_token}",
                }
                admin_headers = {"Authorization": f"Bearer {admin_token}"}
                initially_forbidden = await client.get(
                    "/api/v1/users",
                    headers=employee_headers,
                )
                disabled = await client.patch(
                    f"/api/v1/users/{employee.id}/status",
                    headers=admin_headers,
                    json={"is_active": False},
                )
                while_disabled = await client.get(
                    "/api/v1/users",
                    headers=employee_headers,
                )
                enabled = await client.patch(
                    f"/api/v1/users/{employee.id}/status",
                    headers=admin_headers,
                    json={"is_active": True},
                )
                old_token_after_enable = await client.get(
                    "/api/v1/users",
                    headers=employee_headers,
                )
                current_employee_token = create_access_token(
                    employee.id,
                    1,
                    settings,
                    scope=API_SCOPE,
                )
                current_token_response = await client.get(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {current_employee_token}"},
                )
    finally:
        application.dependency_overrides.clear()

    await async_mysql_session.refresh(employee)
    assert initially_forbidden.status_code == 403
    assert disabled.status_code == 200
    assert disabled.json()["is_active"] is False
    assert "token_version" not in disabled.json()
    assert while_disabled.status_code == 401
    assert enabled.status_code == 200
    assert enabled.json()["is_active"] is True
    assert employee.token_version == 1
    assert old_token_after_enable.status_code == 401
    assert current_token_response.status_code == 403
