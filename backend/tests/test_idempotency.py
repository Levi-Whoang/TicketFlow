import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.errors import ApiError, ErrorCode
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.idempotency import (
    IDEMPOTENCY_REPLAYED_HEADER,
    compute_canonical_request_hash,
    validate_idempotency_key,
)
from app.infrastructure.idempotency_cleanup import (
    purge_expired_idempotency_records,
    run_idempotency_cleanup,
)
from app.main import create_app
from app.models import (
    BUILTIN_ROLE_DETAILS,
    IdempotencyRecord,
    Role,
    Ticket,
    User,
    UserRole,
)


def test_idempotency_key_validation_and_canonical_json_hash() -> None:
    for invalid in (
        None,
        "",
        "short-key-12345",
        "a" * 129,
        "invalid key with spaces",
        "bad/key-1234567890",
    ):
        with pytest.raises(ApiError) as exc_info:
            validate_idempotency_key(invalid)
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == ErrorCode.INVALID_REQUEST
        if invalid:
            assert invalid not in exc_info.value.message

    valid_key = "ticket-create:2026_11.25-001"
    assert validate_idempotency_key(valid_key) == valid_key

    raw_a = json.loads(
        '{"title":"VPN 故障","priority":"high","ticket_type":"fault","meta":{"b":2,"a":1}}',
    )
    raw_b = json.loads(
        '{"meta":{"a":1,"b":2},"ticket_type":"fault","priority":"high","title":"VPN 故障"}',
    )
    assert compute_canonical_request_hash(raw_a) == compute_canonical_request_hash(raw_b)


async def test_idempotency_replay_conflict_user_scope_and_atomic_rollback(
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

    emp1 = User(
        username="idem-emp1",
        email="idem-emp1@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    emp2 = User(
        username="idem-emp2",
        email="idem-emp2@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    async_mysql_session.add_all([emp1, emp2])
    await async_mysql_session.commit()

    h1 = {"Authorization": f"Bearer {create_access_token(emp1.id, 0, settings, scope=API_SCOPE)}"}
    h2 = {"Authorization": f"Bearer {create_access_token(emp2.id, 0, settings, scope=API_SCOPE)}"}

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 缺失与非法幂等键返回 400 INVALID_REQUEST
                missing = await client.post(
                    "/api/v1/tickets",
                    headers=h1,
                    json={
                        "title": "无幂等键测试",
                        "description": "应返回 400",
                        "ticket_type": "fault",
                    },
                )
                assert missing.status_code == 400
                assert missing.json()["error"]["code"] == "INVALID_REQUEST"

                # 首次提交 -> 201 且无重放头
                shared_key = "idem-replay-key-2026-0001"
                first = await client.post(
                    "/api/v1/tickets",
                    headers={
                        **h1,
                        "Idempotency-Key": shared_key,
                        "Content-Type": "application/json",
                    },
                    content='{"title":"邮箱无法登录","description":"提示密码锁定","ticket_type":"fault","priority":"high"}',
                )
                assert first.status_code == 201
                assert IDEMPOTENCY_REPLAYED_HEADER.lower() not in first.headers
                first_id = first.json()["id"]

                # 同键字段顺序不同语义相同 -> 返回原工单并带 Idempotency-Replayed: true
                replay = await client.post(
                    "/api/v1/tickets",
                    headers={
                        **h1,
                        "Idempotency-Key": shared_key,
                        "Content-Type": "application/json",
                    },
                    content='{"priority":"high","ticket_type":"fault","description":"提示密码锁定","title":"邮箱无法登录"}',
                )
                assert replay.status_code == 201
                assert replay.headers.get(IDEMPOTENCY_REPLAYED_HEADER) == "true"
                assert replay.json()["id"] == first_id

                # 同用户同键不同内容 -> 409 BUSINESS_CONFLICT，不覆盖原记录
                conflict = await client.post(
                    "/api/v1/tickets",
                    headers={**h1, "Idempotency-Key": shared_key},
                    json={
                        "title": "完全不同的工单标题",
                        "description": "不同内容",
                        "ticket_type": "software",
                        "priority": "low",
                    },
                )
                assert conflict.status_code == 409
                assert conflict.json()["error"]["code"] == "BUSINESS_CONFLICT"

                # 不同用户使用相同键互不影响 -> 201 创建各自工单
                other_user = await client.post(
                    "/api/v1/tickets",
                    headers={**h2, "Idempotency-Key": shared_key},
                    json={
                        "title": "员工二号使用同键提交",
                        "description": "独立用户命名空间",
                        "ticket_type": "software",
                        "priority": "medium",
                    },
                )
                assert other_user.status_code == 201
                assert other_user.json()["id"] != first_id

                # F-04 原子性验证：模拟建单事务中途审计写入失败，工单与幂等记录均不留脏数据
                def fail_audit(*_args: object, **_kwargs: object) -> None:
                    raise RuntimeError("forced mid-transaction failure")

                monkeypatch.setattr("app.services.tickets.append_audit_log", fail_audit)
                failed_tx = await client.post(
                    "/api/v1/tickets",
                    headers={**h1, "Idempotency-Key": "idem-rollback-key-2026-0009"},
                    json={
                        "title": "事务回滚测试工单",
                        "description": "不应落库",
                        "ticket_type": "fault",
                    },
                )
                monkeypatch.undo()
                assert failed_tx.status_code == 500
    finally:
        application.dependency_overrides.clear()

    total_tickets = await async_mysql_session.scalar(select(func.count()).select_from(Ticket))
    total_idem = await async_mysql_session.scalar(
        select(func.count()).select_from(IdempotencyRecord),
    )
    assert total_tickets == 2
    assert total_idem == 2
    leaked_rollback = await async_mysql_session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.idempotency_key == "idem-rollback-key-2026-0009",
        ),
    )
    assert leaked_rollback is None


def test_expired_idempotency_cleanup_service_and_runner(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    roles = [
        Role(code=code, name=name, description=description)
        for code, (name, description) in BUILTIN_ROLE_DETAILS.items()
    ]
    sync_mysql_session.add_all(roles)
    sync_mysql_session.flush()
    user = User(
        username="cleanup-emp",
        email="cleanup-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
    )
    sync_mysql_session.add(user)
    sync_mysql_session.flush()

    t1 = Ticket(
        submitted_by_id=user.id,
        ticket_type="fault",
        priority="low",
        status="pending_acceptance",
        title="清理测试工单 1",
        description="desc",
    )
    t2 = Ticket(
        submitted_by_id=user.id,
        ticket_type="fault",
        priority="low",
        status="pending_acceptance",
        title="清理测试工单 2",
        description="desc",
    )
    sync_mysql_session.add_all([t1, t2])
    sync_mysql_session.flush()

    now = datetime.now(UTC).replace(tzinfo=None)
    expired = IdempotencyRecord(
        user_id=user.id,
        idempotency_key="idem-expired-record-00001",
        request_hash="a" * 64,
        response_resource_type="ticket",
        response_resource_id=t1.id,
        expires_at=now - timedelta(hours=1),
    )
    active = IdempotencyRecord(
        user_id=user.id,
        idempotency_key="idem-active-record-000002",
        request_hash="b" * 64,
        response_resource_type="ticket",
        response_resource_id=t2.id,
        expires_at=now + timedelta(hours=12),
    )
    sync_mysql_session.add_all([expired, active])
    sync_mysql_session.commit()

    first_purged = purge_expired_idempotency_records(sync_mysql_session, now=now)
    second_purged = purge_expired_idempotency_records(sync_mysql_session, now=now)
    assert first_purged == 1
    assert second_purged == 0

    remaining = list(
        sync_mysql_session.scalars(select(IdempotencyRecord.idempotency_key)).all(),
    )
    assert remaining == ["idem-active-record-000002"]

    settings = mysql_test_settings.model_copy(
        update={"sync_database_url": mysql_test_settings.test_sync_database_url},
    )
    assert run_idempotency_cleanup(settings, now=now + timedelta(hours=24)) == 1
    assert run_idempotency_cleanup(settings, now=now + timedelta(hours=24)) == 0
