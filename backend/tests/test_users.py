from collections.abc import AsyncIterator

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


async def test_admin_user_management_routes(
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
        username="account-admin",
        email="account-admin@example.test",
        password_hash=hash_password("Initial admin password"),
        must_change_password=False,
        user_roles=[UserRole(role=roles_by_code["admin"])],
    )
    employee = User(
        username="account-employee",
        email="account-employee@example.test",
        password_hash=hash_password("Initial employee password"),
        must_change_password=False,
        user_roles=[UserRole(role=roles_by_code["employee"])],
    )
    async_mysql_session.add_all([admin, employee])
    await async_mysql_session.flush()
    employee_id = employee.id
    admin_token = create_access_token(
        admin.id,
        admin.token_version,
        settings,
        scope=API_SCOPE,
    )
    employee_token = create_access_token(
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
                unauthorized = await client.get("/api/v1/users")
                forbidden = await client.get(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {employee_token}"},
                )
                employee_response = await client.post(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={
                        "username": "new-employee",
                        "email": "new-employee@example.com",
                        "initial_password": "Temporary password 2026",
                        "role_code": "employee",
                    },
                )
                technician_response = await client.post(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={
                        "username": "new-technician",
                        "email": "new-technician@example.com",
                        "initial_password": "Temporary password 2027",
                        "role_code": "technician",
                    },
                )
                duplicate_username = await client.post(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={
                        "username": "new-employee",
                        "email": "different-email@example.com",
                        "initial_password": "Temporary password 2028",
                        "role_code": "employee",
                    },
                )
                duplicate_email = await client.post(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={
                        "username": "different-user",
                        "email": "new-employee@example.com",
                        "initial_password": "Temporary password 2029",
                        "role_code": "employee",
                    },
                )
                assert employee_response.status_code == 201, employee_response.text
                listed = await client.get(
                    "/api/v1/users?page=1&page_size=2",
                    headers={"Authorization": f"Bearer {admin_token}"},
                )
                detail = await client.get(
                    f"/api/v1/users/{employee_response.json()['id']}",
                    headers={"Authorization": f"Bearer {admin_token}"},
                )
                missing = await client.get(
                    "/api/v1/users/999999999",
                    headers={"Authorization": f"Bearer {admin_token}"},
                )
                grant_roles = await client.put(
                    f"/api/v1/users/{employee_id}/roles",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"roles": ["technician", "admin"]},
                )
                role_granted_request = await client.get(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {employee_token}"},
                )
                revoke_roles = await client.put(
                    f"/api/v1/users/{employee_id}/roles",
                    headers={"Authorization": f"Bearer {admin_token}"},
                    json={"roles": []},
                )
                role_revoked_request = await client.get(
                    "/api/v1/users",
                    headers={"Authorization": f"Bearer {employee_token}"},
                )
    finally:
        application.dependency_overrides.clear()

    assert unauthorized.status_code == 401
    assert forbidden.status_code == 403
    assert employee_response.status_code == 201
    assert technician_response.status_code == 201
    assert employee_response.json()["roles"] == ["employee"]
    assert technician_response.json()["roles"] == ["employee", "technician"]
    assert employee_response.json()["must_change_password"] is True
    assert "password_hash" not in employee_response.json()
    assert "Temporary password 2026" not in employee_response.text
    assert duplicate_username.status_code == 409
    assert duplicate_email.status_code == 409
    assert listed.status_code == 200
    assert listed.json()["pagination"] == {
        "page": 1,
        "page_size": 2,
        "total": 4,
        "pages": 2,
    }
    assert all("password_hash" not in item for item in listed.json()["items"])
    assert detail.status_code == 200
    assert detail.json()["username"] == "new-employee"
    assert detail.json()["created_at"].endswith("Z")
    assert missing.status_code == 404
    assert grant_roles.status_code == 200
    assert grant_roles.json()["roles"] == ["admin", "employee", "technician"]
    assert role_granted_request.status_code == 200
    assert revoke_roles.status_code == 200
    assert revoke_roles.json()["roles"] == ["employee"]
    assert role_revoked_request.status_code == 403
