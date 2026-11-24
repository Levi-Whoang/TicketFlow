from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import (
    get_employee_user,
    get_technician_user,
    require_roles,
)
from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


async def test_multi_role_union_and_dynamic_permission_checks(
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

    employee = User(
        username="rbac-employee",
        email="rbac-employee@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    technician = User(
        username="rbac-technician",
        email="rbac-technician@example.com",
        password_hash=hash_password("TechnicianPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["technician"]),
        ],
    )
    admin = User(
        username="rbac-admin",
        email="rbac-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["admin"]),
        ],
    )
    multi_role = User(
        username="rbac-multi",
        email="rbac-multi@example.com",
        password_hash=hash_password("MultiRolePass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["technician"]),
            UserRole(role=role_map["admin"]),
        ],
    )
    async_mysql_session.add_all([employee, technician, admin, multi_role])
    await async_mysql_session.flush()

    employee_id = employee.id
    tokens = {
        "employee": create_access_token(employee.id, 0, settings, scope=API_SCOPE),
        "technician": create_access_token(technician.id, 0, settings, scope=API_SCOPE),
        "admin": create_access_token(admin.id, 0, settings, scope=API_SCOPE),
        "multi": create_access_token(multi_role.id, 0, settings, scope=API_SCOPE),
    }

    application = create_app(settings)

    @application.get("/_test/employee-only")
    async def employee_only(
        user: Annotated[User, Depends(get_employee_user)],
    ) -> dict[str, str]:
        return {"user": user.username}

    @application.get("/_test/technician-only")
    async def technician_only(
        user: Annotated[User, Depends(get_technician_user)],
    ) -> dict[str, str]:
        return {"user": user.username}

    @application.get("/_test/tech-or-admin")
    async def tech_or_admin(
        user: Annotated[User, Depends(require_roles("technician", "admin"))],
    ) -> dict[str, str]:
        return {"user": user.username}

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                expected_matrix = [
                    ("employee", "/_test/employee-only", 200),
                    ("employee", "/_test/technician-only", 403),
                    ("employee", "/_test/tech-or-admin", 403),
                    ("employee", "/api/v1/users", 403),
                    ("technician", "/_test/employee-only", 200),
                    ("technician", "/_test/technician-only", 200),
                    ("technician", "/_test/tech-or-admin", 200),
                    ("technician", "/api/v1/users", 403),
                    ("admin", "/_test/employee-only", 200),
                    ("admin", "/_test/technician-only", 403),
                    ("admin", "/_test/tech-or-admin", 200),
                    ("admin", "/api/v1/users", 200),
                    ("multi", "/_test/employee-only", 200),
                    ("multi", "/_test/technician-only", 200),
                    ("multi", "/_test/tech-or-admin", 200),
                    ("multi", "/api/v1/users", 200),
                ]
                for actor, path, expected_status in expected_matrix:
                    resp = await client.get(
                        path,
                        headers={"Authorization": f"Bearer {tokens[actor]}"},
                    )
                    assert resp.status_code == expected_status, (
                        f"{actor} -> {path}: expected {expected_status}, got {resp.status_code}"
                    )

                grant = await client.put(
                    f"/api/v1/users/{employee_id}/roles",
                    headers={"Authorization": f"Bearer {tokens['admin']}"},
                    json={"roles": ["technician"]},
                )
                assert grant.status_code == 200
                employee_now_tech = await client.get(
                    "/_test/technician-only",
                    headers={"Authorization": f"Bearer {tokens['employee']}"},
                )
                employee_me_after_grant = await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {tokens['employee']}"},
                )
                revoke = await client.put(
                    f"/api/v1/users/{employee_id}/roles",
                    headers={"Authorization": f"Bearer {tokens['admin']}"},
                    json={"roles": ["employee"]},
                )
                assert revoke.status_code == 200
                employee_revoked = await client.get(
                    "/_test/technician-only",
                    headers={"Authorization": f"Bearer {tokens['employee']}"},
                )
    finally:
        application.dependency_overrides.clear()

    assert employee_now_tech.status_code == 200
    assert employee_me_after_grant.status_code == 200
    assert employee_me_after_grant.json()["roles"] == ["employee", "technician"]
    assert employee_revoked.status_code == 403
