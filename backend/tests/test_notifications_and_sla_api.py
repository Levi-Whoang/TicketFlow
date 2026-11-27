from collections.abc import AsyncIterator

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.sla import DEFAULT_SLA_RULES
from app.infrastructure.seed import seed_default_sla_rules
from app.main import create_app
from app.models import (
    BUILTIN_ROLE_DETAILS,
    Role,
    SlaRule,
    TicketSla,
    User,
    UserRole,
)


def test_default_sla_rules_seed_is_idempotent(sync_mysql_session: Session) -> None:
    first = seed_default_sla_rules(sync_mysql_session)
    sync_mysql_session.commit()
    second = seed_default_sla_rules(sync_mysql_session)
    sync_mysql_session.commit()

    assert first == len(DEFAULT_SLA_RULES)
    assert second == 0
    total = sync_mysql_session.scalar(select(func.count()).select_from(SlaRule))
    assert total == len(DEFAULT_SLA_RULES)


async def test_notifications_isolation_workflow_events_and_sla_snapshot_immutability(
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
        username="notif-emp",
        email="notif-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech1 = User(
        username="notif-tech1",
        email="notif-tech1@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    tech2 = User(
        username="notif-tech2",
        email="notif-tech2@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    admin = User(
        username="notif-admin",
        email="notif-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["admin"])],
    )
    async_mysql_session.add_all([emp, tech1, tech2, admin])
    await async_mysql_session.commit()
    tech1_id = tech1.id
    tech2_id = tech2.id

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
                # G-11: 管理员 SLA 规则接口校验、防重与非管理员 403
                assert (
                    await client.get("/api/v1/sla-rules", headers=headers["emp"])
                ).status_code == 403
                assert (
                    await client.post(
                        "/api/v1/sla-rules",
                        headers=headers["admin"],
                        json={
                            "ticket_type": "fault",
                            "priority": "urgent",
                            "response_minutes": -5,
                            "resolution_minutes": 60,
                            "warning_before_minutes": 10,
                        },
                    )
                ).status_code == 422
                rule_resp = await client.post(
                    "/api/v1/sla-rules",
                    headers=headers["admin"],
                    json={
                        "ticket_type": "fault",
                        "priority": "urgent",
                        "response_minutes": 20,
                        "resolution_minutes": 100,
                        "warning_before_minutes": 5,
                    },
                )
                assert rule_resp.status_code == 201
                rule_id = rule_resp.json()["id"]
                assert (
                    await client.post(
                        "/api/v1/sla-rules",
                        headers=headers["admin"],
                        json={
                            "ticket_type": "fault",
                            "priority": "urgent",
                            "response_minutes": 30,
                            "resolution_minutes": 120,
                            "warning_before_minutes": 10,
                        },
                    )
                ).status_code == 409

                # G-09: 创建工单固化 SLA 快照，后续修改规则不影响既有工单快照
                t1 = await client.post(
                    "/api/v1/tickets",
                    headers={**headers["emp"], "Idempotency-Key": "idem-sla-snap-ticket-0001"},
                    json={
                        "title": "核心交换机链路抖动",
                        "description": "机房告警",
                        "ticket_type": "fault",
                        "priority": "urgent",
                    },
                )
                assert t1.status_code == 201
                t1_id = t1.json()["id"]
                t1_sla_before = t1.json()["sla"]
                assert t1_sla_before is not None
                assert t1_sla_before["warning_before_minutes"] == 5

                updated_rule = await client.patch(
                    f"/api/v1/sla-rules/{rule_id}",
                    headers=headers["admin"],
                    json={
                        "response_minutes": 60,
                        "resolution_minutes": 300,
                        "warning_before_minutes": 20,
                    },
                )
                assert updated_rule.status_code == 200

                t1_after_rule_change = (
                    await client.get(f"/api/v1/tickets/{t1_id}", headers=headers["emp"])
                ).json()
                assert (
                    t1_after_rule_change["sla"]["response_due_at"]
                    == t1_sla_before["response_due_at"]
                )
                assert t1_after_rule_change["sla"]["warning_before_minutes"] == 5

                # G-03 & G-10: 分配/转派/开始/公开回复/解决/重开触发通知与 SLA 时间写入
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t1_id}/assign",
                        headers=headers["admin"],
                        json={"assignee_id": tech1_id},
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t1_id}/transfer",
                        headers=headers["admin"],
                        json={"assignee_id": tech2_id, "reason": "交接二线"},
                    )
                ).status_code == 200
                assert (
                    await client.post(f"/api/v1/tickets/{t1_id}/start", headers=headers["tech2"])
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t1_id}/comments",
                        headers=headers["tech2"],
                        json={"visibility": "public", "content": "已切换备用链路"},
                    )
                ).status_code == 201
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t1_id}/resolve",
                        headers=headers["tech2"],
                        json={"summary": "链路恢复稳定"},
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t1_id}/reopen",
                        headers=headers["emp"],
                        json={"reason": "丢包率仍偏高"},
                    )
                ).status_code == 200

                # G-02: 验证各自仅可见本人通知、跨用户标记已读 404、已读计数归零
                tech1_notifs = (
                    await client.get("/api/v1/notifications", headers=headers["tech1"])
                ).json()
                tech2_notifs = (
                    await client.get("/api/v1/notifications", headers=headers["tech2"])
                ).json()
                emp_notifs = (
                    await client.get("/api/v1/notifications", headers=headers["emp"])
                ).json()

                assert tech1_notifs["unread_count"] == 1
                assert tech1_notifs["items"][0]["notification_type"] == "ticket_assigned"
                assert tech2_notifs["unread_count"] == 2
                assert {item["notification_type"] for item in tech2_notifs["items"]} == {
                    "ticket_transferred",
                    "ticket_reopened",
                }
                assert emp_notifs["unread_count"] == 2
                assert {item["notification_type"] for item in emp_notifs["items"]} == {
                    "ticket_commented",
                    "ticket_resolved",
                }

                emp_notif_id = emp_notifs["items"][0]["id"]
                assert (
                    await client.patch(
                        f"/api/v1/notifications/{emp_notif_id}/read",
                        headers=headers["tech1"],
                    )
                ).status_code == 404
                marked = await client.patch(
                    f"/api/v1/notifications/{emp_notif_id}/read",
                    headers=headers["emp"],
                )
                assert marked.status_code == 200
                assert marked.json()["is_read"] is True

                read_all = await client.post(
                    "/api/v1/notifications/read-all",
                    headers=headers["tech2"],
                )
                assert read_all.status_code == 200
                assert read_all.json()["updated_count"] == 2
                assert (await client.get("/api/v1/notifications", headers=headers["tech2"])).json()[
                    "unread_count"
                ] == 0
    finally:
        application.dependency_overrides.clear()

    saved_sla = await async_mysql_session.scalar(
        select(TicketSla).where(TicketSla.ticket_id == t1_id),
    )
    assert saved_sla is not None
    assert saved_sla.first_response_at is not None
    assert saved_sla.first_resolved_at is not None
