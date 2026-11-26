"""Redis 键规范、统计缓存命中/失效与登录/建单/评论接口限流真实集成测试。"""

import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.infrastructure.redis_client import AsyncRedisClient, RedisKeys
from app.main import create_app
from app.models import Role, User, UserRole


async def _seed_users(session: AsyncSession) -> dict[str, User]:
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
        ("emp1", "emp1@ticketflow.com", ("employee",)),
        ("emp2", "emp2@ticketflow.com", ("employee",)),
        ("tech1", "tech1@ticketflow.com", ("employee", "technician")),
    )
    users: dict[str, User] = {}
    for username, email, role_codes in specs:
        user = User(
            username=username,
            email=email,
            password_hash=hash_password("RateLimitPass123!"),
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


def _build_app(
    settings: Settings,
    session: AsyncSession,
    **overrides: Any,
) -> tuple[Any, Settings]:
    test_settings = settings.model_copy(
        update={
            "database_url": settings.test_database_url,
            "sync_database_url": settings.test_sync_database_url,
            **overrides,
        },
    )
    application = create_app(test_settings)

    async def _override_session() -> Any:
        yield session

    application.dependency_overrides[get_async_session] = _override_session
    return application, test_settings


async def test_redis_key_conventions_and_ttl_enforcement(
    mysql_test_settings: Settings,
) -> None:
    """验证 Redis 键具备统一前缀、不泄露敏感明文且强制设置正整数 TTL。"""
    raw_secret_ip = "203.0.113.42"
    rl_key = RedisKeys.rate_limit("auth_login", f"ip:{raw_secret_ip}")
    assert rl_key.startswith(f"{RedisKeys.PREFIX}:ratelimit:auth_login:")
    assert raw_secret_ip not in rl_key

    stats_key = RedisKeys.ticket_stats(2, "abc123")
    assert stats_key == f"{RedisKeys.PREFIX}:stats:tickets:v2:abc123"

    client = AsyncRedisClient.create(mysql_test_settings.redis_url.get_secret_value())
    try:
        assert await client.ping() is True
        with pytest.raises(ValueError, match="正整数过期时间"):
            await client.set(f"{RedisKeys.PREFIX}:test:no_ttl", "v", ex=0)
    finally:
        await client.close()


async def test_statistics_redis_cache_hit_and_invalidation(
    async_mysql_session: AsyncSession,
    mysql_test_settings: Settings,
) -> None:
    """验证统计接口首次 MISS、重复 HIT，工单创建/分配后版本号递增并立即刷新缓存。"""
    users = await _seed_users(async_mysql_session)
    application, test_settings = _build_app(
        mysql_test_settings,
        async_mysql_session,
        stats_cache_ttl_seconds=60,
    )

    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            admin_headers = _auth_header(test_settings, users["admin"])
            emp_headers = _auth_header(test_settings, users["emp1"])

            # 首次查询工单统计：MISS
            first = await client.get("/api/v1/statistics/tickets", headers=admin_headers)
            assert first.status_code == 200
            assert first.headers["X-Cache"] == "MISS"
            assert first.json()["total_tickets"] == 0

            # 重复查询：命中 Redis 缓存
            second = await client.get("/api/v1/statistics/tickets", headers=admin_headers)
            assert second.status_code == 200
            assert second.headers["X-Cache"] == "HIT"
            assert second.json()["total_tickets"] == 0

            # 技术员负载同样支持缓存命中
            tech_first = await client.get("/api/v1/statistics/technicians", headers=admin_headers)
            assert tech_first.status_code == 200
            assert tech_first.headers["X-Cache"] == "MISS"
            tech_second = await client.get("/api/v1/statistics/technicians", headers=admin_headers)
            assert tech_second.status_code == 200
            assert tech_second.headers["X-Cache"] == "HIT"

            # 员工创建新工单 -> 触发统计缓存版本递增失效
            create_resp = await client.post(
                "/api/v1/tickets",
                headers={**emp_headers, "Idempotency-Key": f"cache-test-{uuid.uuid4()}"},
                json={
                    "title": "缓存失效验证工单",
                    "description": "创建工单后统计必须立即刷新",
                    "ticket_type": "fault",
                    "priority": "high",
                },
            )
            assert create_resp.status_code == 201
            ticket_id = create_resp.json()["id"]

            after_create = await client.get("/api/v1/statistics/tickets", headers=admin_headers)
            assert after_create.status_code == 200
            assert after_create.headers["X-Cache"] == "MISS"
            assert after_create.json()["total_tickets"] == 1
            assert after_create.json()["pending_acceptance_count"] == 1

            # 再次查询命中新版本缓存
            after_create_hit = await client.get(
                "/api/v1/statistics/tickets",
                headers=admin_headers,
            )
            assert after_create_hit.headers["X-Cache"] == "HIT"

            # 管理员分配工单 -> 技术员负载缓存立即失效并反映新负载
            assign_resp = await client.post(
                f"/api/v1/tickets/{ticket_id}/assign",
                headers=admin_headers,
                json={"assignee_id": users["tech1"].id, "reason": "触发负载缓存失效"},
            )
            assert assign_resp.status_code == 200

            tech_after = await client.get("/api/v1/statistics/technicians", headers=admin_headers)
            assert tech_after.status_code == 200
            assert tech_after.headers["X-Cache"] == "MISS"
            assert tech_after.json()["items"][0]["username"] == "tech1"
            assert tech_after.json()["items"][0]["assigned_count"] == 1


async def test_login_rate_limit_returns_429_and_isolates_sources(
    async_mysql_session: AsyncSession,
    mysql_test_settings: Settings,
) -> None:
    """验证登录接口超限返回 429 与 Retry-After，且不同来源 IP 互不影响。"""
    await _seed_users(async_mysql_session)
    application, _ = _build_app(
        mysql_test_settings,
        async_mysql_session,
        rate_limit_enabled=True,
        rate_limit_login_max_requests=3,
        rate_limit_login_window_seconds=60,
    )

    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application, client=("10.10.0.1", 50001)),
            base_url="http://testserver",
        ) as client_a:
            for _ in range(3):
                resp = await client_a.post(
                    "/api/v1/auth/login",
                    json={"identifier": "emp1", "password": "WrongPassword123!"},
                )
                assert resp.status_code == 401

            blocked = await client_a.post(
                "/api/v1/auth/login",
                json={"identifier": "emp1", "password": "RateLimitPass123!"},
            )
            assert blocked.status_code == 429
            assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
            retry_after = int(blocked.headers["Retry-After"])
            assert 1 <= retry_after <= 60

        # 不同来源 IP 的正常登录不受影响
        async with AsyncClient(
            transport=ASGITransport(app=application, client=("10.10.0.2", 50002)),
            base_url="http://testserver",
        ) as client_b:
            ok = await client_b.post(
                "/api/v1/auth/login",
                json={"identifier": "emp1", "password": "RateLimitPass123!"},
            )
            assert ok.status_code == 200


async def test_ticket_create_and_comment_rate_limit_isolates_users(
    async_mysql_session: AsyncSession,
    mysql_test_settings: Settings,
) -> None:
    """验证创建工单与评论按用户 ID 独立限流，超限返回 429 + Retry-After，其他用户不受误伤。"""
    users = await _seed_users(async_mysql_session)
    application, test_settings = _build_app(
        mysql_test_settings,
        async_mysql_session,
        rate_limit_enabled=True,
        rate_limit_ticket_create_max_requests=2,
        rate_limit_ticket_create_window_seconds=60,
        rate_limit_comment_create_max_requests=2,
        rate_limit_comment_create_window_seconds=60,
    )

    async with application.router.lifespan_context(application):
        async with AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            emp1_headers = _auth_header(test_settings, users["emp1"])
            emp2_headers = _auth_header(test_settings, users["emp2"])
            admin_headers = _auth_header(test_settings, users["admin"])

            created_ids: list[int] = []
            for idx in range(2):
                r = await client.post(
                    "/api/v1/tickets",
                    headers={
                        **emp1_headers,
                        "Idempotency-Key": f"rl-ticket-1-{idx}-{uuid.uuid4()}",
                    },
                    json={
                        "title": f"限流测试工单 {idx}",
                        "description": "测试建单限流阈值",
                        "ticket_type": "software",
                        "priority": "medium",
                    },
                )
                assert r.status_code == 201
                created_ids.append(r.json()["id"])

            # emp1 第 3 次建单触发 429
            blocked_create = await client.post(
                "/api/v1/tickets",
                headers={**emp1_headers, "Idempotency-Key": f"rl-ticket-1-3-{uuid.uuid4()}"},
                json={
                    "title": "超限工单",
                    "description": "应触发 429",
                    "ticket_type": "software",
                    "priority": "medium",
                },
            )
            assert blocked_create.status_code == 429
            assert blocked_create.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
            assert int(blocked_create.headers["Retry-After"]) >= 1

            # emp2 建单不受 emp1 限流影响
            emp2_create = await client.post(
                "/api/v1/tickets",
                headers={**emp2_headers, "Idempotency-Key": f"rl-ticket-2-0-{uuid.uuid4()}"},
                json={
                    "title": "其他员工正常建单",
                    "description": "不应被误伤",
                    "ticket_type": "fault",
                    "priority": "low",
                },
            )
            assert emp2_create.status_code == 201

            # 为第一张工单分配处理人以便测试评论限流
            ticket_id = created_ids[0]
            assign_resp = await client.post(
                f"/api/v1/tickets/{ticket_id}/assign",
                headers=admin_headers,
                json={"assignee_id": users["tech1"].id},
            )
            assert assign_resp.status_code == 200

            for idx in range(2):
                c = await client.post(
                    f"/api/v1/tickets/{ticket_id}/comments",
                    headers=emp1_headers,
                    json={"content": f"员工补充说明 {idx}", "visibility": "public"},
                )
                assert c.status_code == 201

            # emp1 第 3 条评论触发 429
            blocked_comment = await client.post(
                f"/api/v1/tickets/{ticket_id}/comments",
                headers=emp1_headers,
                json={"content": "超限评论", "visibility": "public"},
            )
            assert blocked_comment.status_code == 429
            assert blocked_comment.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
            assert int(blocked_comment.headers["Retry-After"]) >= 1

            # 管理员评论同一工单不受 emp1 限流影响
            admin_comment = await client.post(
                f"/api/v1/tickets/{ticket_id}/comments",
                headers=admin_headers,
                json={"content": "管理员内部协调备注", "visibility": "internal"},
            )
            assert admin_comment.status_code == 201
