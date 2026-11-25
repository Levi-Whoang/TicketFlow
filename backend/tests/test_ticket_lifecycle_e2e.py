import asyncio
from collections.abc import AsyncIterator

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, AuditLog, Role, User, UserRole


async def test_full_ticket_lifecycle_reopen_first_response_history_and_audits(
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

    emp = User(
        username="life-emp",
        email="life-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    emp_other = User(
        username="life-emp-other",
        email="life-emp-other@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech = User(
        username="life-tech",
        email="life-tech@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    admin = User(
        username="life-admin",
        email="life-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["admin"])],
    )
    async_mysql_session.add_all([emp, emp_other, tech, admin])
    await async_mysql_session.commit()
    tech_id = tech.id

    headers = {
        name: {"Authorization": f"Bearer {create_access_token(u.id, 0, settings, scope=API_SCOPE)}"}
        for name, u in [
            ("emp", emp),
            ("emp_other", emp_other),
            ("tech", tech),
            ("admin", admin),
        ]
    }

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. 员工提交工单
                created = await client.post(
                    "/api/v1/tickets",
                    headers={**headers["emp"], "Idempotency-Key": "idem-lifecycle-e2e-00001"},
                    json={
                        "title": "无法连接公司核心数据库",
                        "description": "研发测试机连接 3307 报 Access Denied",
                        "ticket_type": "fault",
                        "priority": "high",
                    },
                )
                assert created.status_code == 201
                tid = created.json()["id"]
                assert created.json()["first_response_at"] is None

                # 2. 管理员分配给技术人员
                assigned = await client.post(
                    f"/api/v1/tickets/{tid}/assign",
                    headers=headers["admin"],
                    json={"assignee_id": tech_id, "reason": "指派数据库值班技术员"},
                )
                assert assigned.status_code == 200
                assert assigned.json()["status"] == "assigned"

                # 3. 技术员开始处理
                started = await client.post(
                    f"/api/v1/tickets/{tid}/start",
                    headers=headers["tech"],
                )
                assert started.status_code == 200
                assert started.json()["status"] == "in_progress"

                # 4. E-06: 内部备注与员工自身回复均不写入 first_response_at
                await client.post(
                    f"/api/v1/tickets/{tid}/comments",
                    headers=headers["tech"],
                    json={"visibility": "internal", "content": "内部核查白名单网段"},
                )
                await client.post(
                    f"/api/v1/tickets/{tid}/comments",
                    headers=headers["emp"],
                    json={"visibility": "public", "content": "补充：本机 IP 为 10.8.0.15"},
                )
                before_tech_pub = (
                    await client.get(f"/api/v1/tickets/{tid}", headers=headers["emp"])
                ).json()
                assert before_tech_pub["first_response_at"] is None

                # 技术人员首次公开回复写入 first_response_at，后续公开回复不覆盖
                await client.post(
                    f"/api/v1/tickets/{tid}/comments",
                    headers=headers["tech"],
                    json={"visibility": "public", "content": "正在为您放通 10.8.0.15 白名单"},
                )
                first_resp_time = (
                    await client.get(f"/api/v1/tickets/{tid}", headers=headers["emp"])
                ).json()["first_response_at"]
                assert first_resp_time is not None

                await asyncio.sleep(0.02)
                await client.post(
                    f"/api/v1/tickets/{tid}/comments",
                    headers=headers["tech"],
                    json={"visibility": "public", "content": "防火墙策略已下发完毕"},
                )
                after_second_pub = (
                    await client.get(f"/api/v1/tickets/{tid}", headers=headers["emp"])
                ).json()["first_response_at"]
                assert after_second_pub == first_resp_time

                # 5. E-07: 技术员标记解决 -> pending_confirmation
                resolved1 = await client.post(
                    f"/api/v1/tickets/{tid}/resolve",
                    headers=headers["tech"],
                    json={"summary": "已放通白名单并刷新权限表"},
                )
                assert resolved1.status_code == 200
                assert resolved1.json()["status"] == "pending_confirmation"
                first_resolved_at = resolved1.json()["first_resolved_at"]
                assert first_resolved_at is not None

                # 管理员不能代替提交员工关闭或重新打开
                assert (
                    await client.post(f"/api/v1/tickets/{tid}/close", headers=headers["admin"])
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/reopen",
                        headers=headers["admin"],
                        json={"reason": "管理员代重开"},
                    )
                ).status_code == 403

                # 6. E-08: 重新打开回到 in_progress，保留原处理人与 first_resolved_at
                reopened = await client.post(
                    f"/api/v1/tickets/{tid}/reopen",
                    headers=headers["emp"],
                    json={"reason": "只读库仍报权限不足，请一并授权"},
                )
                assert reopened.status_code == 200
                assert reopened.json()["status"] == "in_progress"
                assert reopened.json()["assignee"]["id"] == tech_id
                assert reopened.json()["first_resolved_at"] == first_resolved_at

                # 7. 技术员再次解决 -> 保留首次解决时间 first_resolved_at
                resolved2 = await client.post(
                    f"/api/v1/tickets/{tid}/resolve",
                    headers=headers["tech"],
                    json={"summary": "只读从库账号权限已补齐"},
                )
                assert resolved2.status_code == 200
                assert resolved2.json()["status"] == "pending_confirmation"
                assert resolved2.json()["first_resolved_at"] == first_resolved_at

                # 8. 员工确认关闭 -> closed；关闭后不能重复关闭或重新打开
                closed = await client.post(
                    f"/api/v1/tickets/{tid}/close",
                    headers=headers["emp"],
                    json={"reason": "主从库均已连接正常，确认解决"},
                )
                assert closed.status_code == 200
                assert closed.json()["status"] == "closed"
                assert closed.json()["closed_at"] is not None

                assert (
                    await client.post(f"/api/v1/tickets/{tid}/close", headers=headers["emp"])
                ).status_code == 409
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/reopen",
                        headers=headers["emp"],
                        json={"reason": "关闭后再重开"},
                    )
                ).status_code == 409

                # 9. E-09: 状态历史查询与不可见隔离
                assert (
                    await client.get(
                        f"/api/v1/tickets/{tid}/history",
                        headers=headers["emp_other"],
                    )
                ).status_code == 404
                history = await client.get(
                    f"/api/v1/tickets/{tid}/history",
                    headers=headers["emp"],
                )
                assert history.status_code == 200
                transitions = [
                    (item["from_status"], item["to_status"]) for item in history.json()["items"]
                ]
                assert transitions == [
                    (None, "pending_acceptance"),
                    ("pending_acceptance", "assigned"),
                    ("assigned", "in_progress"),
                    ("in_progress", "pending_confirmation"),
                    ("pending_confirmation", "in_progress"),
                    ("in_progress", "pending_confirmation"),
                    ("pending_confirmation", "closed"),
                ]
    finally:
        application.dependency_overrides.clear()

    # 10. E-11: 验证关键审计事件全部写入
    recorded_actions = set(
        (
            await async_mysql_session.scalars(
                select(AuditLog.action).where(AuditLog.ticket_id == tid),
            )
        ).all(),
    )
    assert {
        "ticket.created",
        "ticket.assigned",
        "ticket.started",
        "ticket.internal_note_added",
        "ticket.comment_added",
        "ticket.resolved",
        "ticket.reopened",
        "ticket.closed",
    }.issubset(recorded_actions)
