from collections.abc import AsyncIterator
from datetime import datetime

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.tickets import TicketPriority, TicketStatus, TicketType
from app.main import create_app
from app.models import (
    BUILTIN_ROLE_DETAILS,
    AuditLog,
    Role,
    Ticket,
    TicketStatusHistory,
    User,
    UserRole,
)


async def _seed_actors(
    session: AsyncSession,
    settings: Settings,
) -> tuple[dict[str, User], dict[str, dict[str, str]]]:
    roles = [
        Role(code=code, name=name, description=description)
        for code, (name, description) in BUILTIN_ROLE_DETAILS.items()
    ]
    session.add_all(roles)
    await session.flush()
    role_map = {role.code: role for role in roles}

    emp1 = User(
        username="emp1",
        email="emp1@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    emp2 = User(
        username="emp2",
        email="emp2@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech1 = User(
        username="tech1",
        email="tech1@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["technician"]),
        ],
    )
    tech2 = User(
        username="tech2",
        email="tech2@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["technician"]),
        ],
    )
    admin = User(
        username="admin1",
        email="admin1@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["admin"]),
        ],
    )
    session.add_all([emp1, emp2, tech1, tech2, admin])
    await session.flush()
    actors = {"emp1": emp1, "emp2": emp2, "tech1": tech1, "tech2": tech2, "admin": admin}
    headers = {
        key: {
            "Authorization": f"Bearer {create_access_token(u.id, 0, settings, scope=API_SCOPE)}",
        }
        for key, u in actors.items()
    }
    return actors, headers


async def test_ticket_create_visibility_filtering_and_stable_priority_sort(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    actors, headers = await _seed_actors(async_mysql_session, settings)
    emp1_id = actors["emp1"].id
    emp2_id = actors["emp2"].id
    tech1_id = actors["tech1"].id
    tech2_id = actors["tech2"].id

    # 预先放入技术员已分配工单以测试可见边界
    assigned_to_tech1 = Ticket(
        submitted_by_id=emp2_id,
        assignee_id=tech1_id,
        ticket_type=TicketType.SOFTWARE.value,
        priority=TicketPriority.URGENT.value,
        status=TicketStatus.ASSIGNED.value,
        title="安装数据分析套件 100% 紧急",
        description="财务结账软件授权申请",
        created_at=datetime(2026, 11, 24, 8, 0, 0),
        updated_at=datetime(2026, 11, 24, 8, 30, 0),
    )
    assigned_to_tech2 = Ticket(
        submitted_by_id=emp2_id,
        assignee_id=tech2_id,
        ticket_type=TicketType.PERMISSION.value,
        priority=TicketPriority.LOW.value,
        status=TicketStatus.IN_PROGRESS.value,
        title="开通测试库只读权限",
        description="研发排查只读账号申请",
        created_at=datetime(2026, 11, 24, 9, 0, 0),
        updated_at=datetime(2026, 11, 24, 9, 30, 0),
    )
    async_mysql_session.add_all([assigned_to_tech1, assigned_to_tech2])
    await async_mysql_session.commit()
    tech1_ticket_id = assigned_to_tech1.id
    tech2_ticket_id = assigned_to_tech2.id

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # D-03: 员工创建工单，尝试伪造 submitted_by_id 被忽略，初始状态历史和审计原子落库
                created1 = await client.post(
                    "/api/v1/tickets",
                    headers={
                        **headers["emp1"],
                        "Idempotency-Key": "idem-query-vis-ticket-001",
                    },
                    json={
                        "title": "VPN 连接超时故障",
                        "description": "早上 9 点起深圳办公室 VPN 无法拨号",
                        "ticket_type": "fault",
                        "priority": "high",
                        "submitted_by_id": emp2_id,
                    },
                )
                created2 = await client.post(
                    "/api/v1/tickets",
                    headers={
                        **headers["emp1"],
                        "Idempotency-Key": "idem-query-vis-ticket-002",
                    },
                    json={
                        "title": "申请 IDE 插件",
                        "description": "日常开发需要代码检查插件",
                        "ticket_type": "software",
                        "priority": "medium",
                    },
                )
                assert created1.status_code == 201
                assert created2.status_code == 201
                t1_id = created1.json()["id"]
                assert created1.json()["submitted_by"] == {"id": emp1_id, "username": "emp1"}
                assert created1.json()["status"] == "pending_acceptance"

                # D-04: 可见性隔离
                emp1_list = await client.get("/api/v1/tickets", headers=headers["emp1"])
                assert emp1_list.status_code == 200
                assert emp1_list.json()["pagination"]["total"] == 2
                assert (
                    await client.get(
                        f"/api/v1/tickets/{tech1_ticket_id}",
                        headers=headers["emp1"],
                    )
                ).status_code == 404

                # tech1 可见：待领取池 2 张 + 本人负责 1 张 = 3 张；不可见 tech2 负责工单
                tech1_list = await client.get("/api/v1/tickets", headers=headers["tech1"])
                assert tech1_list.status_code == 200
                assert tech1_list.json()["pagination"]["total"] == 3
                assert (
                    await client.get(
                        f"/api/v1/tickets/{tech2_ticket_id}",
                        headers=headers["tech1"],
                    )
                ).status_code == 404

                # admin 可见全部 4 张
                admin_list = await client.get("/api/v1/tickets", headers=headers["admin"])
                assert admin_list.status_code == 200
                assert admin_list.json()["pagination"]["total"] == 4

                # D-05 & D-06: 分页边界、枚举、处理人筛选权限、时区范围与排序校验
                assert (
                    await client.get("/api/v1/tickets?page=0", headers=headers["emp1"])
                ).status_code == 422
                assert (
                    await client.get("/api/v1/tickets?page_size=101", headers=headers["emp1"])
                ).status_code == 422
                assert (
                    await client.get("/api/v1/tickets?status=unknown", headers=headers["emp1"])
                ).status_code == 422
                assert (
                    await client.get(
                        f"/api/v1/tickets?assignee_id={tech1_id}",
                        headers=headers["emp1"],
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        "/api/v1/tickets?created_from=2026-11-24T00:00:00",
                        headers=headers["admin"],
                    )
                ).status_code == 422
                assert (
                    await client.get(
                        "/api/v1/tickets?created_from=2026-11-25T00:00:00Z"
                        "&created_to=2026-11-24T00:00:00Z",
                        headers=headers["admin"],
                    )
                ).status_code == 422

                # 百分比字面量关键词查询（不会把 100% 当成通配符匹配所有工单）
                literal_pct = await client.get(
                    "/api/v1/tickets",
                    params={"keyword": "100%"},
                    headers=headers["admin"],
                )
                assert literal_pct.status_code == 200
                assert [item["id"] for item in literal_pct.json()["items"]] == [tech1_ticket_id]

                # 组合筛选 + 时间范围
                early_range = await client.get(
                    "/api/v1/tickets",
                    params={
                        "ticket_type": "software",
                        "created_from": "2026-11-24T07:00:00Z",
                        "created_to": "2026-11-24T08:30:00Z",
                    },
                    headers=headers["admin"],
                )
                assert early_range.status_code == 200
                assert [item["id"] for item in early_range.json()["items"]] == [tech1_ticket_id]

                # 优先级降序：urgent > high > medium > low（非字母序）
                sorted_desc = await client.get(
                    "/api/v1/tickets?sort_by=priority&sort_order=desc",
                    headers=headers["admin"],
                )
                assert sorted_desc.status_code == 200
                assert [item["priority"] for item in sorted_desc.json()["items"]] == [
                    "urgent",
                    "high",
                    "medium",
                    "low",
                ]

                sorted_asc = await client.get(
                    "/api/v1/tickets?sort_by=priority&sort_order=asc",
                    headers=headers["admin"],
                )
                assert [item["priority"] for item in sorted_asc.json()["items"]] == [
                    "low",
                    "medium",
                    "high",
                    "urgent",
                ]

                # D-12: OpenAPI 包含工单筛选参数、示例与错误响应定义
                openapi = (await client.get("/openapi.json")).json()
                list_op = openapi["paths"]["/api/v1/tickets"]["get"]
                param_names = {p["name"] for p in list_op["parameters"]}
                assert {
                    "page",
                    "page_size",
                    "status",
                    "ticket_type",
                    "priority",
                    "assignee_id",
                    "created_from",
                    "created_to",
                    "keyword",
                    "sort_by",
                    "sort_order",
                }.issubset(param_names)
                assert "422" in list_op["responses"]
    finally:
        application.dependency_overrides.clear()

    histories = list(
        (
            await async_mysql_session.scalars(
                select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == t1_id),
            )
        ).all(),
    )
    assert len(histories) == 1
    assert histories[0].from_status is None
    assert histories[0].to_status == "pending_acceptance"

    audits = list(
        (
            await async_mysql_session.scalars(
                select(AuditLog).where(
                    AuditLog.ticket_id == t1_id,
                    AuditLog.action == "ticket.created",
                ),
            )
        ).all(),
    )
    assert len(audits) == 1
