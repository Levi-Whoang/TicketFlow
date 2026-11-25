import asyncio

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.idempotency import IDEMPOTENCY_REPLAYED_HEADER
from app.main import create_app
from app.models import (
    BUILTIN_ROLE_DETAILS,
    AuditLog,
    IdempotencyRecord,
    Role,
    Ticket,
    TicketStatusHistory,
    User,
    UserRole,
)


async def test_mysql_concurrent_duplicate_ticket_submission_creates_single_ticket(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """使用真实 MySQL 8 独立连接池并发发送 6 次相同幂等请求，验证仅生成 1 张工单。"""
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
        username="conc-idem-emp",
        email="conc-idem-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    async_mysql_session.add(emp)
    await async_mysql_session.commit()

    headers = {
        "Authorization": f"Bearer {create_access_token(emp.id, 0, settings, scope=API_SCOPE)}",
        "Idempotency-Key": "idem-concurrent-submit-2026-001",
    }
    payload = {
        "title": "并发重复提交压测工单",
        "description": "网络抖动导致前端连续重试 6 次",
        "ticket_type": "fault",
        "priority": "high",
    }

    application = create_app(settings)
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            responses = await asyncio.gather(
                *(client.post("/api/v1/tickets", headers=headers, json=payload) for _ in range(6)),
            )

    assert all(resp.status_code == 201 for resp in responses)
    ticket_ids = {resp.json()["id"] for resp in responses}
    assert len(ticket_ids) == 1
    replayed_count = sum(
        1 for resp in responses if resp.headers.get(IDEMPOTENCY_REPLAYED_HEADER) == "true"
    )
    assert replayed_count == 5

    async_mysql_session.expire_all()
    assert await async_mysql_session.scalar(select(func.count()).select_from(Ticket)) == 1
    assert (
        await async_mysql_session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1
    )
    assert (
        await async_mysql_session.scalar(select(func.count()).select_from(TicketStatusHistory)) == 1
    )
    assert (
        await async_mysql_session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "ticket.created"),
        )
        == 1
    )
