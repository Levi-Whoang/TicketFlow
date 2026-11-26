"""管理员工单统计、SLA 达成率、技术员负载与只读审计日志真实 MySQL 集成测试。"""

from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.tickets import TicketPriority, TicketStatus, TicketType
from app.main import create_app
from app.models import Role, Ticket, TicketSla, User, UserRole
from app.services.audit import AuditAction, append_audit_log
from app.services.sla import append_ticket_sla_snapshot


async def _seed_actors(session: AsyncSession) -> dict[str, User]:
    roles: dict[str, Role] = {}
    for code, name in (
        ("employee", "员工"),
        ("technician", "技术人员"),
        ("admin", "管理员"),
    ):
        role = Role(code=code, name=name)
        session.add(role)
        roles[code] = role
    await session.flush()

    specs = (
        ("admin", "admin@ticketflow.com", ("employee", "admin")),
        ("employee1", "employee1@ticketflow.com", ("employee",)),
        ("tech1", "tech1@ticketflow.com", ("employee", "technician")),
        ("tech2", "tech2@ticketflow.com", ("employee", "technician")),
    )
    users: dict[str, User] = {}
    for username, email, role_codes in specs:
        user = User(
            username=username,
            email=email,
            password_hash=hash_password("StageHPassword123!"),
            is_active=True,
            must_change_password=False,
        )
        session.add(user)
        await session.flush()
        for code in role_codes:
            session.add(UserRole(user_id=user.id, role_id=roles[code].id))
        users[username] = user
    await session.commit()
    return users


def _auth_header(settings: Settings, user: User) -> dict[str, str]:
    token = create_access_token(
        user.id,
        user.token_version,
        settings,
        scope=API_SCOPE,
    )
    return {"Authorization": f"Bearer {token}"}


def _build_test_app(settings: Settings, session: AsyncSession) -> Any:
    test_settings = settings.model_copy(
        update={
            "database_url": settings.test_database_url,
            "sync_database_url": settings.test_sync_database_url,
        },
    )
    application = create_app(test_settings)

    async def _override_session() -> Any:
        yield session

    application.dependency_overrides[get_async_session] = _override_session
    return application, test_settings


async def test_statistics_metrics_technician_workload_and_permissions(
    async_mysql_session: AsyncSession,
    mysql_test_settings: Settings,
) -> None:
    """验证工单总量、状态分布、超时量、响应/解决均值、SLA 达成率、技术员负载与管理员鉴权。"""
    users = await _seed_actors(async_mysql_session)
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)

    # 工单 A：fault/high，tech1 按时首次响应（+600s）并按时解决（+1800s），已关闭
    t_a_created = now - timedelta(hours=3)
    ticket_a = Ticket(
        submitted_by_id=users["employee1"].id,
        assignee_id=users["tech1"].id,
        ticket_type=TicketType.FAULT.value,
        priority=TicketPriority.HIGH.value,
        status=TicketStatus.CLOSED.value,
        title="按时解决的故障工单",
        description="用于验证响应均值、解决均值与 SLA 达成",
        assigned_at=t_a_created + timedelta(minutes=2),
        first_response_at=t_a_created + timedelta(seconds=600),
        first_resolved_at=t_a_created + timedelta(seconds=1800),
        resolved_at=t_a_created + timedelta(seconds=1800),
        closed_at=t_a_created + timedelta(seconds=2400),
        created_at=t_a_created,
        updated_at=t_a_created + timedelta(seconds=2400),
    )
    # 工单 B：software/urgent，tech1 处理中，已超过响应与解决 SLA 截止时间（当前超时）
    t_b_created = now - timedelta(hours=10)
    ticket_b = Ticket(
        submitted_by_id=users["employee1"].id,
        assignee_id=users["tech1"].id,
        ticket_type=TicketType.SOFTWARE.value,
        priority=TicketPriority.URGENT.value,
        status=TicketStatus.IN_PROGRESS.value,
        title="已超时的紧急软件工单",
        description="仍在处理中且已过 SLA 截止时间",
        assigned_at=t_b_created + timedelta(minutes=5),
        created_at=t_b_created,
        updated_at=t_b_created + timedelta(minutes=10),
    )
    # 工单 C：permission/low，待受理，仍在 SLA 内
    t_c_created = now - timedelta(minutes=10)
    ticket_c = Ticket(
        submitted_by_id=users["employee1"].id,
        assignee_id=None,
        ticket_type=TicketType.PERMISSION.value,
        priority=TicketPriority.LOW.value,
        status=TicketStatus.PENDING_ACCEPTANCE.value,
        title="新建权限申请工单",
        description="待受理且未超时",
        created_at=t_c_created,
        updated_at=t_c_created,
    )
    # 工单 D：fault/medium，tech2 待确认，响应超时（+3600s > 1800s）但解决按时（+5400s <= 14400s）
    t_d_created = now - timedelta(hours=2)
    ticket_d = Ticket(
        submitted_by_id=users["employee1"].id,
        assignee_id=users["tech2"].id,
        ticket_type=TicketType.FAULT.value,
        priority=TicketPriority.MEDIUM.value,
        status=TicketStatus.PENDING_CONFIRMATION.value,
        title="响应超时但解决按时的故障工单",
        description="用于验证响应与解决 SLA 分别统计",
        assigned_at=t_d_created + timedelta(minutes=5),
        first_response_at=t_d_created + timedelta(seconds=3600),
        first_resolved_at=t_d_created + timedelta(seconds=5400),
        resolved_at=t_d_created + timedelta(seconds=5400),
        created_at=t_d_created,
        updated_at=t_d_created + timedelta(seconds=5400),
    )
    # 工单 E：已软删除，必须被统计排除
    ticket_e = Ticket(
        submitted_by_id=users["employee1"].id,
        assignee_id=users["tech2"].id,
        ticket_type=TicketType.FAULT.value,
        priority=TicketPriority.URGENT.value,
        status=TicketStatus.IN_PROGRESS.value,
        title="已软删除异常工单",
        description="统计查询不得计入",
        deleted_at=now - timedelta(minutes=1),
        deleted_by_id=users["admin"].id,
        delete_reason="重复测试数据",
        created_at=now - timedelta(hours=1),
        updated_at=now - timedelta(minutes=1),
    )

    async_mysql_session.add_all([ticket_a, ticket_b, ticket_c, ticket_d, ticket_e])
    await async_mysql_session.flush()

    for ticket in (ticket_a, ticket_b, ticket_c, ticket_d, ticket_e):
        await append_ticket_sla_snapshot(
            async_mysql_session,
            ticket_id=ticket.id,
            ticket_type=ticket.ticket_type,
            priority=ticket.priority,
            created_at=ticket.created_at,
        )
    await async_mysql_session.flush()

    # 同步已响应/已解决实绩时间戳到 TicketSla，并让 ticket_d 响应截止为 +1800s 以便精确断言
    await async_mysql_session.execute(
        update(TicketSla)
        .where(TicketSla.ticket_id == ticket_a.id)
        .values(
            response_due_at=t_a_created + timedelta(seconds=1800),
            resolution_due_at=t_a_created + timedelta(seconds=7200),
            first_response_at=ticket_a.first_response_at,
            first_resolved_at=ticket_a.first_resolved_at,
        ),
    )
    await async_mysql_session.execute(
        update(TicketSla)
        .where(TicketSla.ticket_id == ticket_b.id)
        .values(
            response_due_at=t_b_created + timedelta(seconds=900),
            resolution_due_at=t_b_created + timedelta(seconds=3600),
        ),
    )
    await async_mysql_session.execute(
        update(TicketSla)
        .where(TicketSla.ticket_id == ticket_c.id)
        .values(
            response_due_at=t_c_created + timedelta(hours=4),
            resolution_due_at=t_c_created + timedelta(hours=24),
        ),
    )
    await async_mysql_session.execute(
        update(TicketSla)
        .where(TicketSla.ticket_id == ticket_d.id)
        .values(
            response_due_at=t_d_created + timedelta(seconds=1800),
            resolution_due_at=t_d_created + timedelta(seconds=14400),
            first_response_at=ticket_d.first_response_at,
            first_resolved_at=ticket_d.first_resolved_at,
        ),
    )
    await async_mysql_session.commit()

    application, test_settings = _build_test_app(mysql_test_settings, async_mysql_session)
    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            # 非管理员拒绝访问
            for role_name in ("employee1", "tech1"):
                headers = _auth_header(test_settings, users[role_name])
                assert (
                    await client.get("/api/v1/statistics/tickets", headers=headers)
                ).status_code == 403
                assert (
                    await client.get("/api/v1/statistics/technicians", headers=headers)
                ).status_code == 403
                assert (await client.get("/api/v1/audit-logs", headers=headers)).status_code == 403

            admin_headers = _auth_header(test_settings, users["admin"])
            resp = await client.get("/api/v1/statistics/tickets", headers=admin_headers)
            assert resp.status_code == 200
            data = resp.json()

            assert data["total_tickets"] == 4
            assert data["pending_acceptance_count"] == 1
            assert data["assigned_count"] == 0
            assert data["in_progress_count"] == 1
            assert data["pending_count"] == 2
            assert data["pending_confirmation_count"] == 1
            assert data["closed_count"] == 1
            assert data["cancelled_count"] == 0
            assert data["rejected_count"] == 0
            # ticket_b（处理中超时）与 ticket_d（待确认且响应已超时）均计入活动超时
            assert data["overdue_count"] == 2
            assert data["by_type"] == {"fault": 2, "software": 1, "permission": 1}
            # 首次响应均值：(600 + 3600) / 2 = 2100s；解决均值：(1800 + 5400) / 2 = 3600s
            assert data["avg_first_response_seconds"] == 2100
            assert data["avg_resolution_seconds"] == 3600
            # 响应 SLA：ticket_a 达成，ticket_b/ticket_d 违约 -> 1/3
            assert data["response_sla_total"] == 3
            assert data["response_sla_met"] == 1
            assert data["response_sla_compliance_rate"] == round(1 / 3, 4)
            # 解决 SLA：ticket_a/ticket_d 达成，ticket_b 违约 -> 2/3
            assert data["resolution_sla_total"] == 3
            assert data["resolution_sla_met"] == 2
            assert data["resolution_sla_compliance_rate"] == round(2 / 3, 4)
            # 综合 SLA：ticket_a 全达标，ticket_b/ticket_d 违约 -> 1/3
            assert data["sla_evaluated_tickets"] == 3
            assert data["sla_met_tickets"] == 1
            assert data["sla_compliance_rate"] == round(1 / 3, 4)

            # 按类型与时间范围筛选
            fault_resp = await client.get(
                "/api/v1/statistics/tickets",
                params={"ticket_type": "fault"},
                headers=admin_headers,
            )
            assert fault_resp.status_code == 200
            assert fault_resp.json()["total_tickets"] == 2
            assert fault_resp.json()["closed_count"] == 1

            recent_from = (now - timedelta(hours=1)).replace(tzinfo=UTC).isoformat()
            recent_resp = await client.get(
                "/api/v1/statistics/tickets",
                params={"created_from": recent_from},
                headers=admin_headers,
            )
            assert recent_resp.status_code == 200
            assert recent_resp.json()["total_tickets"] == 1

            # 倒置时间范围与无时区参数返回 422
            bad_range = await client.get(
                "/api/v1/statistics/tickets",
                params={
                    "created_from": (now + timedelta(hours=1)).replace(tzinfo=UTC).isoformat(),
                    "created_to": now.replace(tzinfo=UTC).isoformat(),
                },
                headers=admin_headers,
            )
            assert bad_range.status_code == 422

            # 技术员负载统计
            tech_resp = await client.get("/api/v1/statistics/technicians", headers=admin_headers)
            assert tech_resp.status_code == 200
            items = {item["username"]: item for item in tech_resp.json()["items"]}
            assert set(items.keys()) == {"tech1", "tech2"}
            assert items["tech1"]["in_progress_count"] == 1
            assert items["tech1"]["active_count"] == 1
            assert items["tech1"]["closed_count"] == 1
            assert items["tech1"]["total_assigned_count"] == 2
            assert items["tech1"]["overdue_count"] == 1
            assert items["tech1"]["avg_first_response_seconds"] == 600
            assert items["tech1"]["avg_resolution_seconds"] == 1800

            assert items["tech2"]["pending_confirmation_count"] == 1
            assert items["tech2"]["active_count"] == 0
            assert items["tech2"]["total_assigned_count"] == 1
            assert items["tech2"]["overdue_count"] == 1


async def test_audit_logs_read_only_and_multi_filter(
    async_mysql_session: AsyncSession,
    mysql_test_settings: Settings,
) -> None:
    """验证管理员只读审计日志支持工单/操作人/动作/时间筛选且拒绝任何写操作。"""
    users = await _seed_actors(async_mysql_session)
    ticket = Ticket(
        submitted_by_id=users["employee1"].id,
        ticket_type=TicketType.FAULT.value,
        priority=TicketPriority.MEDIUM.value,
        status=TicketStatus.PENDING_ACCEPTANCE.value,
        title="审计查询测试工单",
        description="用于验证审计多维筛选",
    )
    async_mysql_session.add(ticket)
    await async_mysql_session.flush()

    append_audit_log(
        async_mysql_session,
        actor_id=users["employee1"].id,
        ticket_id=ticket.id,
        action=AuditAction.TICKET_CREATED,
        entity_type="ticket",
        entity_id=ticket.id,
        after_data={"status": "pending_acceptance"},
        request_id="req-audit-1",
    )
    append_audit_log(
        async_mysql_session,
        actor_id=users["admin"].id,
        ticket_id=ticket.id,
        action=AuditAction.TICKET_ASSIGNED,
        entity_type="ticket",
        entity_id=ticket.id,
        before_data={"assignee_id": None},
        after_data={"assignee_id": users["tech1"].id},
        reason="指派值班技术员",
        request_id="req-audit-2",
    )
    await async_mysql_session.commit()

    application, test_settings = _build_test_app(mysql_test_settings, async_mysql_session)
    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            admin_headers = _auth_header(test_settings, users["admin"])

            # 全量查询与分页
            all_resp = await client.get(
                "/api/v1/audit-logs",
                params={"ticket_id": ticket.id},
                headers=admin_headers,
            )
            assert all_resp.status_code == 200
            body = all_resp.json()
            assert body["pagination"]["total"] == 2
            assert len(body["items"]) == 2
            assert body["items"][0]["action"] == AuditAction.TICKET_ASSIGNED.value
            assert body["items"][0]["actor_username"] == "admin"
            assert body["items"][1]["action"] == AuditAction.TICKET_CREATED.value
            assert body["items"][1]["actor_username"] == "employee1"

            # 按操作人与动作组合筛选
            filtered = await client.get(
                "/api/v1/audit-logs",
                params={
                    "actor_id": users["admin"].id,
                    "action": AuditAction.TICKET_ASSIGNED.value,
                },
                headers=admin_headers,
            )
            assert filtered.status_code == 200
            assert filtered.json()["pagination"]["total"] == 1
            assert filtered.json()["items"][0]["reason"] == "指派值班技术员"

            # 非法动作枚举返回 422
            invalid_action = await client.get(
                "/api/v1/audit-logs",
                params={"action": "ticket.nonexistent"},
                headers=admin_headers,
            )
            assert invalid_action.status_code == 422

            # 审计日志严格只读，写方法均被拒绝（405）
            assert (
                await client.post("/api/v1/audit-logs", json={}, headers=admin_headers)
            ).status_code == 405
            assert (
                await client.delete("/api/v1/audit-logs", headers=admin_headers)
            ).status_code == 405
