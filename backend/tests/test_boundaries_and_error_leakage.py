import asyncio

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


async def test_boundary_inputs_unique_index_race_and_error_non_leakage(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """覆盖边界输入、MySQL 唯一索引/分配并发竞争与 500/401/409 零敏感泄露检查。"""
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

    emp = User(
        username="bound-emp",
        email="bound-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech = User(
        username="bound-tech",
        email="bound-tech@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    admin = User(
        username="bound-admin",
        email="bound-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["admin"])],
    )
    async_mysql_session.add_all([emp, tech, admin])
    await async_mysql_session.commit()
    tech_id = tech.id

    h_emp = {"Authorization": f"Bearer {create_access_token(emp.id, 0, settings, scope=API_SCOPE)}"}
    h_tech = {
        "Authorization": f"Bearer {create_access_token(tech.id, 0, settings, scope=API_SCOPE)}",
    }
    h_admin = {
        "Authorization": f"Bearer {create_access_token(admin.id, 0, settings, scope=API_SCOPE)}",
    }

    application = create_app(settings)

    @application.get("/_test/internal-db-boom")
    async def internal_db_boom() -> dict[str, str]:
        raise RuntimeError(
            "SQL=SELECT password_hash FROM users; DSN=mysql://ticketflow:SuperSecretPass@db/tf",
        )

    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # F-07: 超长标题、空描述、非法枚举、非法角色
            assert (
                await client.post(
                    "/api/v1/tickets",
                    headers={**h_emp, "Idempotency-Key": "idem-bound-long-title-001"},
                    json={
                        "title": "T" * 201,
                        "description": "正常描述",
                        "ticket_type": "fault",
                    },
                )
            ).status_code == 422
            assert (
                await client.post(
                    "/api/v1/tickets",
                    headers={**h_emp, "Idempotency-Key": "idem-bound-empty-desc-002"},
                    json={
                        "title": "正常标题",
                        "description": "    ",
                        "ticket_type": "fault",
                    },
                )
            ).status_code == 422
            assert (
                await client.post(
                    "/api/v1/tickets",
                    headers={**h_emp, "Idempotency-Key": "idem-bound-bad-enum-00003"},
                    json={
                        "title": "正常标题",
                        "description": "正常描述",
                        "ticket_type": "invalid_type",
                    },
                )
            ).status_code == 422
            assert (
                await client.post(
                    "/api/v1/users",
                    headers=h_admin,
                    json={
                        "username": "bad-role-user",
                        "email": "bad-role@example.com",
                        "initial_password": "ValidPassword2026!",
                        "role_code": "superadmin",
                    },
                )
            ).status_code == 422

            # F-07: 真实 MySQL 并发重复用户名竞争 -> 仅 1 个 201、其余 409
            dup_user_payload = {
                "username": "race-user-01",
                "email": "race-user-01@example.com",
                "initial_password": "RaceUserPassword2026!",
                "role_code": "employee",
            }
            user_race = await asyncio.gather(
                client.post("/api/v1/users", headers=h_admin, json=dup_user_payload),
                client.post("/api/v1/users", headers=h_admin, json=dup_user_payload),
            )
            assert sorted(r.status_code for r in user_race) == [201, 409]
            for resp in user_race:
                assert "RaceUserPassword2026!" not in resp.text
                assert "uq_users_" not in resp.text
                assert "SELECT" not in resp.text

            # F-07: 管理员分配与技术员领取真实 MySQL 并发竞争 -> 仅 1 个 200、1 个 409
            t_resp = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": "idem-assign-claim-race-01"},
                json={
                    "title": "分配与领取并发竞争工单",
                    "description": "验证不会产生双处理人",
                    "ticket_type": "fault",
                    "priority": "high",
                },
            )
            assert t_resp.status_code == 201
            tid = t_resp.json()["id"]
            race_assign_claim = await asyncio.gather(
                client.post(
                    f"/api/v1/tickets/{tid}/assign",
                    headers=h_admin,
                    json={"assignee_id": tech_id},
                ),
                client.post(f"/api/v1/tickets/{tid}/claim", headers=h_tech),
            )
            assert sorted(r.status_code for r in race_assign_claim) == [200, 409]

            # F-08: 500 未捕获异常不泄露 SQL、密码、堆栈或配置
            boom = await client.get("/_test/internal-db-boom")
            assert boom.status_code == 500
            assert boom.json() == {
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "服务器内部错误",
                    "details": [],
                },
            }
            for secret_marker in ("SELECT", "SuperSecretPass", "mysql://", "Traceback"):
                assert secret_marker not in boom.text

            # F-08: 400 非法幂等键与 401 认证失败不回显敏感请求头
            bad_idem = "bad/secret-idem-key-token"
            bad_idem_resp = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": bad_idem},
                json={
                    "title": "非法键测试",
                    "description": "不回显键",
                    "ticket_type": "fault",
                },
            )
            assert bad_idem_resp.status_code == 400
            assert bad_idem not in bad_idem_resp.text

            bad_jwt = "eyJhbGciOiJIUzI1NiJ9.tampered-secret-jwt.sig"
            auth_fail = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {bad_jwt}"},
            )
            assert auth_fail.status_code == 401
            assert bad_jwt not in auth_fail.text
            assert settings.jwt_secret_key.get_secret_value() not in auth_fail.text
