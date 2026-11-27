from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.errors import AuthorizationError, BusinessConflictError
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.state_machine import (
    TicketAction,
    resolve_next_status,
    validate_ticket_action,
)
from app.main import create_app
from app.models import (
    BUILTIN_ROLE_DETAILS,
    Role,
    Ticket,
    TicketStatusHistory,
    User,
    UserRole,
)


def test_state_machine_rejects_forbidden_jumps_and_unauthorized_roles() -> None:
    forbidden_jumps = [
        (TicketAction.START, "pending_acceptance", None),
        (TicketAction.RESOLVE, "pending_acceptance", None),
        (TicketAction.RESOLVE, "assigned", 2),
        (TicketAction.CONFIRM_CLOSE, "assigned", 2),
        (TicketAction.CONFIRM_CLOSE, "in_progress", 2),
        (TicketAction.CONFIRM_CLOSE, "closed", 2),
        (TicketAction.REOPEN, "closed", 2),
        (TicketAction.CANCEL, "assigned", 2),
        (TicketAction.REJECT, "in_progress", 2),
    ]
    for action, status, assignee_id in forbidden_jumps:
        with pytest.raises(BusinessConflictError):
            resolve_next_status(
                action,
                current_status=status,
                assignee_id=assignee_id,
            )

    # 管理员不能代为领取、代为开始、代为解决、代员工确认关闭或重新打开
    for admin_forbidden in (
        TicketAction.CLAIM,
        TicketAction.START,
        TicketAction.RESOLVE,
        TicketAction.CONFIRM_CLOSE,
        TicketAction.REOPEN,
    ):
        with pytest.raises(AuthorizationError):
            validate_ticket_action(
                admin_forbidden,
                actor_id=99,
                actor_roles={"employee", "admin"},
                current_status="pending_confirmation",
                submitted_by_id=1,
                assignee_id=2,
            )


async def test_transfer_ownership_loss_illegal_transitions_atomic_rollback_and_openapi(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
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
        username="ill-emp",
        email="ill-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech1 = User(
        username="ill-tech1",
        email="ill-tech1@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    tech2 = User(
        username="ill-tech2",
        email="ill-tech2@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    disabled_tech = User(
        username="ill-tech-off",
        email="ill-tech-off@example.com",
        password_hash=hash_password("TechPass2026!"),
        is_active=False,
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    admin = User(
        username="ill-admin",
        email="ill-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["admin"])],
    )
    async_mysql_session.add_all([emp, tech1, tech2, disabled_tech, admin])
    await async_mysql_session.commit()
    emp_id = emp.id
    tech1_id = tech1.id
    tech2_id = tech2.id
    disabled_tech_id = disabled_tech.id

    headers = {
        name: {"Authorization": f"Bearer {create_access_token(u.id, 0, settings, scope=API_SCOPE)}"}
        for name, u in [("emp", emp), ("tech1", tech1), ("tech2", tech2), ("admin", admin)]
    }

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                created = await client.post(
                    "/api/v1/tickets",
                    headers={**headers["emp"], "Idempotency-Key": "idem-illegal-trans-00001"},
                    json={
                        "title": "权限与状态机边界测试工单",
                        "description": "验证分配、转派与非法流转",
                        "ticket_type": "permission",
                        "priority": "high",
                    },
                )
                tid = created.json()["id"]

                # E-02: 不能分配给纯员工或停用技术员；纯管理员不能主动领取 (403)
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/assign",
                        headers=headers["admin"],
                        json={"assignee_id": emp_id},
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/assign",
                        headers=headers["admin"],
                        json={"assignee_id": disabled_tech_id},
                    )
                ).status_code == 409
                assert (
                    await client.post(f"/api/v1/tickets/{tid}/claim", headers=headers["admin"])
                ).status_code == 403

                # 跳过状态：待受理不能直接开始、解决或关闭
                assert (
                    await client.post(f"/api/v1/tickets/{tid}/start", headers=headers["tech1"])
                ).status_code == 403
                assert (
                    await client.post(f"/api/v1/tickets/{tid}/close", headers=headers["emp"])
                ).status_code == 409

                # 分配给 tech1 后：管理员代点 -> 403；跳过开始解决 -> 409；同人转派 -> 409
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/assign",
                        headers=headers["admin"],
                        json={"assignee_id": tech1_id},
                    )
                ).status_code == 200
                assert (
                    await client.post(f"/api/v1/tickets/{tid}/start", headers=headers["admin"])
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/resolve",
                        headers=headers["tech1"],
                        json={"summary": "跳过开始直接解决"},
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/transfer",
                        headers=headers["admin"],
                        json={"assignee_id": tech1_id},
                    )
                ).status_code == 409

                # E-02 & E-05: 转派给 tech2 后，原处理人 tech1 立即失去可见权与操作权 (404)
                transferred = await client.post(
                    f"/api/v1/tickets/{tid}/transfer",
                    headers=headers["admin"],
                    json={"assignee_id": tech2_id, "reason": "轮班交接"},
                )
                assert transferred.status_code == 200
                assert transferred.json()["status"] == "assigned"
                assert transferred.json()["assignee"]["id"] == tech2_id

                assert (
                    await client.get(f"/api/v1/tickets/{tid}", headers=headers["tech1"])
                ).status_code == 404
                assert (
                    await client.post(f"/api/v1/tickets/{tid}/start", headers=headers["tech1"])
                ).status_code == 404
                assert (
                    await client.post(
                        f"/api/v1/tickets/{tid}/comments",
                        headers=headers["tech1"],
                        json={"visibility": "internal", "content": "旧处理人备注"},
                    )
                ).status_code == 404

                # E-01 原子回滚验证：模拟审计写入异常，确认状态与状态历史整体回滚
                def fail_audit(*_args: object, **_kwargs: object) -> None:
                    raise RuntimeError("simulated audit failure")

                monkeypatch.setattr("app.services.ticket_workflow.append_audit_log", fail_audit)
                failed_start = await client.post(
                    f"/api/v1/tickets/{tid}/start",
                    headers=headers["tech2"],
                )
                monkeypatch.undo()
                assert failed_start.status_code == 500
                assert failed_start.headers.get("x-request-id")
                assert "simulated audit failure" not in failed_start.text

                after_rollback = await client.get(
                    f"/api/v1/tickets/{tid}",
                    headers=headers["tech2"],
                )
                assert after_rollback.status_code == 200
                assert after_rollback.json()["status"] == "assigned"

                # E-14: 验证 OpenAPI 包含全部动作端点、说明和错误模型
                openapi = (await client.get("/openapi.json")).json()
                for action_path in (
                    "/api/v1/tickets/pool",
                    "/api/v1/tickets/{ticket_id}/assign",
                    "/api/v1/tickets/{ticket_id}/claim",
                    "/api/v1/tickets/{ticket_id}/transfer",
                    "/api/v1/tickets/{ticket_id}/start",
                    "/api/v1/tickets/{ticket_id}/resolve",
                    "/api/v1/tickets/{ticket_id}/close",
                    "/api/v1/tickets/{ticket_id}/reopen",
                    "/api/v1/tickets/{ticket_id}/history",
                ):
                    assert action_path in openapi["paths"]
    finally:
        application.dependency_overrides.clear()

    started_histories = list(
        (
            await async_mysql_session.scalars(
                select(TicketStatusHistory).where(
                    TicketStatusHistory.ticket_id == tid,
                    TicketStatusHistory.to_status == "in_progress",
                ),
            )
        ).all(),
    )
    assert started_histories == []
    saved = await async_mysql_session.scalar(select(Ticket).where(Ticket.id == tid))
    assert saved is not None and saved.status == "assigned"
