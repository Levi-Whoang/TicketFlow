import asyncio

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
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


async def test_mysql_concurrent_claim_allows_only_single_winner_and_pool_excludes_claimed(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """使用独立连接池在真实 MySQL 8 上验证多技术员并发领取同一工单仅一人成功。"""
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
        username="conc-emp",
        email="conc-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    techs = [
        User(
            username=f"conc-tech-{idx}",
            email=f"conc-tech-{idx}@example.com",
            password_hash=hash_password("TechPass2026!"),
            must_change_password=False,
            user_roles=[
                UserRole(role=role_map["employee"]),
                UserRole(role=role_map["technician"]),
            ],
        )
        for idx in range(1, 6)
    ]
    async_mysql_session.add_all([emp, *techs])
    await async_mysql_session.commit()

    emp_headers = {
        "Authorization": f"Bearer {create_access_token(emp.id, 0, settings, scope=API_SCOPE)}",
    }
    tech_headers_list = [
        (
            tech.id,
            {
                "Authorization": (
                    f"Bearer {create_access_token(tech.id, 0, settings, scope=API_SCOPE)}"
                ),
            },
        )
        for tech in techs
    ]

    # 不覆盖 get_async_session，让每个并发请求使用真实 AsyncEngine 独立事务竞争 MySQL 行更新
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 纯员工不能访问待领取池
            assert (
                await client.get("/api/v1/tickets/pool", headers=emp_headers)
            ).status_code == 403

            created = await client.post(
                "/api/v1/tickets",
                headers={**emp_headers, "Idempotency-Key": "idem-conc-claim-ticket-01"},
                json={
                    "title": "并发领取竞争压测工单",
                    "description": "5 名技术员同时点击领取",
                    "ticket_type": "fault",
                    "priority": "urgent",
                },
            )
            assert created.status_code == 201
            ticket_id = created.json()["id"]

            pool_before = await client.get(
                "/api/v1/tickets/pool",
                headers=tech_headers_list[0][1],
            )
            assert pool_before.status_code == 200
            assert [item["id"] for item in pool_before.json()["items"]] == [ticket_id]

            responses = await asyncio.gather(
                *(
                    client.post(f"/api/v1/tickets/{ticket_id}/claim", headers=hdrs)
                    for _, hdrs in tech_headers_list
                ),
            )

            pool_after = await client.get(
                "/api/v1/tickets/pool",
                headers=tech_headers_list[0][1],
            )
            assert pool_after.status_code == 200
            assert pool_after.json()["items"] == []

    status_codes = sorted(resp.status_code for resp in responses)
    assert status_codes == [200, 409, 409, 409, 409]
    winner_response = next(resp for resp in responses if resp.status_code == 200)
    winner_id = winner_response.json()["assignee"]["id"]

    async_mysql_session.expire_all()
    saved_ticket = await async_mysql_session.scalar(select(Ticket).where(Ticket.id == ticket_id))
    assert saved_ticket is not None
    assert saved_ticket.status == "assigned"
    assert saved_ticket.assignee_id == winner_id

    claim_histories = list(
        (
            await async_mysql_session.scalars(
                select(TicketStatusHistory).where(
                    TicketStatusHistory.ticket_id == ticket_id,
                    TicketStatusHistory.to_status == "assigned",
                ),
            )
        ).all(),
    )
    assert len(claim_histories) == 1
    assert claim_histories[0].actor_id == winner_id

    claim_audits = list(
        (
            await async_mysql_session.scalars(
                select(AuditLog).where(
                    AuditLog.ticket_id == ticket_id,
                    AuditLog.action == "ticket.claimed",
                ),
            )
        ).all(),
    )
    assert len(claim_audits) == 1
    assert claim_audits[0].actor_id == winner_id
