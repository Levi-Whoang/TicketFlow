"""一审问题专项回归测试（覆盖 P0、P1 及高危 P2 修复，严格采用每请求独立 AsyncSession）。"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.config import (
    PROJECT_ROOT,
    Settings,
    SettingsError,
    load_settings,
    validate_runtime_settings,
)
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.infrastructure.mail import InMemoryMailSender
from app.infrastructure.rate_limiter import InMemoryRateLimiter, RedisRateLimiter
from app.infrastructure.redis_client import AsyncRedisClient, RedisKeys
from app.infrastructure.seed import seed_initial_accounts
from app.main import create_app
from app.models import (
    BUILTIN_ROLE_DETAILS,
    Role,
    Ticket,
    TicketSla,
    User,
    UserRole,
)
from app.services.sla_scan import scan_sla_deadlines_sync


def _test_settings(base: Settings, **overrides: object) -> Settings:
    return base.model_copy(
        update={
            "database_url": base.test_database_url,
            "sync_database_url": base.test_sync_database_url,
            **overrides,
        },
    )


def _bearer(settings: Settings, user: User) -> dict[str, str]:
    token = create_access_token(user.id, user.token_version, settings, scope=API_SCOPE)
    return {"Authorization": f"Bearer {token}"}


async def _seed_actors(session: AsyncSession) -> dict[str, User]:
    roles: dict[str, Role] = {}
    for code, (name, desc) in BUILTIN_ROLE_DETAILS.items():
        role = Role(code=code, name=name, description=desc)
        session.add(role)
        roles[code] = role
    await session.flush()

    specs = (
        ("admin1", "admin1@example.com", ("employee", "admin")),
        ("admin2", "admin2@example.com", ("employee", "admin")),
        ("emp1", "emp1@example.com", ("employee",)),
        ("tech1", "tech1@example.com", ("employee", "technician")),
        ("tech2", "tech2@example.com", ("employee", "technician")),
    )
    users: dict[str, User] = {}
    for username, email, role_codes in specs:
        user = User(
            username=username,
            email=email,
            password_hash=hash_password("AuditSecurePass2026!"),
            is_active=True,
            must_change_password=False,
            user_roles=[UserRole(role=roles[code]) for code in role_codes],
        )
        session.add(user)
        users[username] = user
    await session.commit()
    return users


def test_production_config_guardrails_and_url_validation() -> None:
    """A-P1-15 & A-P2-08: 生产环境禁止演示播种与默认口令，且校验尾斜杠 CORS 与非法 URL。"""
    base = load_settings(PROJECT_ROOT / ".env.example")

    prod_bad = base.model_copy(
        update={
            "app_env": "production",
            "debug": False,
            "demo_seed_enabled": True,
        },
    )
    with pytest.raises(SettingsError) as exc_info:
        validate_runtime_settings(prod_bad)
    msg = str(exc_info.value)
    assert "demo_seed_enabled" in msg
    assert "jwt_secret_key" in msg
    assert "seed_admin_password" in msg

    trailing_cors = base.model_copy(update={"cors_origins": ["http://localhost:3000/"]})
    with pytest.raises(SettingsError, match="cors_origins"):
        validate_runtime_settings(trailing_cors)

    mismatched_sync = base.model_copy(
        update={"sync_database_url": SecretStr("mysql+pymysql://u:p@127.0.0.1:3307/other_db")},
    )
    with pytest.raises(SettingsError, match="sync_database_url"):
        validate_runtime_settings(mismatched_sync)

    bad_ipv6 = base.model_copy(
        update={"database_url": SecretStr("mysql+asyncmy://u:p@[invalid/db")},
    )
    with pytest.raises(SettingsError, match="database_url"):
        validate_runtime_settings(bad_ipv6)


async def test_unhandled_500_has_request_id_cors_and_405_preserves_allow(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A-P1-03 / A-P2-09 / A-P3-04: 500 携带 X-Request-ID 与 CORS 并记堆栈，405 保留 Allow。"""
    settings = load_settings(PROJECT_ROOT / ".env.example")
    application = create_app(settings)

    @application.get("/_audit/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("sensitive_sql_leak_marker")

    capsys.readouterr()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/_audit/boom", headers={"Origin": "http://localhost:3000"})
        method_not_allowed = await client.post("/health")

    assert resp.status_code == 500
    assert resp.headers.get("x-request-id")
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "sensitive_sql_leak_marker" not in resp.text

    stderr_lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    parsed_logs = [json.loads(line) for line in stderr_lines]
    error_logs = [
        entry
        for entry in parsed_logs
        if entry.get("logger") == "ticketflow.request" and entry.get("level") == "ERROR"
    ]
    assert error_logs
    assert "RuntimeError: sensitive_sql_leak_marker" in error_logs[-1].get("exc_info", "")
    assert error_logs[-1]["request_id"] == resp.headers["x-request-id"]

    assert method_not_allowed.status_code == 405
    assert "GET" in method_not_allowed.headers.get("allow", "")


async def test_trusted_proxy_ip_extraction_and_inmemory_fallback(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """A-P1-01 & A-P1-04 & A-P1-05: 信任代理提取真实客户端 IP、防伪造、改密限流与内存降级。"""
    users = await _seed_actors(async_mysql_session)
    settings = _test_settings(
        mysql_test_settings,
        trusted_proxy_cidrs=["172.18.0.0/16"],
        rate_limit_enabled=True,
        rate_limit_login_max_requests=2,
        rate_limit_login_window_seconds=60,
        rate_limit_password_change_max_requests=2,
        rate_limit_password_change_window_seconds=60,
    )
    application = create_app(settings)

    async with application.router.lifespan_context(application):
        # 经受信任 Nginx 代理（172.18.0.5）转发的不同客户端 IP 互不影响
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application, client=("172.18.0.5", 40001)),
            base_url="http://testserver",
        ) as proxy_client:
            for _ in range(2):
                r = await proxy_client.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": "198.51.100.10"},
                    json={"identifier": "emp1", "password": "WrongPassword123!"},
                )
                assert r.status_code == 401
            blocked = await proxy_client.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "198.51.100.10"},
                json={"identifier": "emp1", "password": "AuditSecurePass2026!"},
            )
            assert blocked.status_code == 429

            # 另一位浏览器用户的 X-Forwarded-For 不被前者牵连
            other_ok = await proxy_client.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "198.51.100.20"},
                json={"identifier": "emp1", "password": "AuditSecurePass2026!"},
            )
            assert other_ok.status_code == 200

            # 改密接口受限流保护（A-P1-04）
            emp_headers = _bearer(settings, users["emp1"])
            for _ in range(2):
                bad_pw = await proxy_client.post(
                    "/api/v1/auth/password",
                    headers={**emp_headers, "X-Forwarded-For": "198.51.100.20"},
                    json={
                        "old_password": "WrongOldPassword1!",
                        "new_password": "NewValidPass2026!",
                    },
                )
                assert bad_pw.status_code == 401
            pw_429 = await proxy_client.post(
                "/api/v1/auth/password",
                headers={**emp_headers, "X-Forwarded-For": "198.51.100.20"},
                json={"old_password": "WrongOldPassword1!", "new_password": "NewValidPass2026!"},
            )
            assert pw_429.status_code == 429

        # 非受信任直连客户端伪造 X-Forwarded-For 无法绕过 IP 限流
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application, client=("203.0.113.7", 40002)),
            base_url="http://testserver",
        ) as untrusted_client:
            for fake_ip in ("1.1.1.1", "2.2.2.2"):
                r = await untrusted_client.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": fake_ip},
                    json={"identifier": "emp1", "password": "WrongPassword123!"},
                )
                assert r.status_code == 401
            spoof_blocked = await untrusted_client.post(
                "/api/v1/auth/login",
                headers={"X-Forwarded-For": "3.3.3.3"},
                json={"identifier": "emp1", "password": "AuditSecurePass2026!"},
            )
            assert spoof_blocked.status_code == 429

    # 进程内降级限流器单元测试
    mem = InMemoryRateLimiter()
    assert mem.check_and_consume(scope="s", subject="u", max_requests=1, window_seconds=30).allowed
    assert not mem.check_and_consume(
        scope="s",
        subject="u",
        max_requests=1,
        window_seconds=30,
    ).allowed


async def test_redis_lua_rate_limiter_does_not_extend_ttl_near_expiry(
    mysql_test_settings: Settings,
) -> None:
    """A-P1-02: Redis Lua 限流脚本在窗口最后 500ms 内不得重置 EXPIRE。"""
    client = AsyncRedisClient.create(mysql_test_settings.redis_url.get_secret_value())
    limiter = RedisRateLimiter(client)
    scope = f"pttl_test_{uuid.uuid4().hex[:8]}"
    subject = "ip:198.51.100.99"
    key = RedisKeys.rate_limit(scope, subject)
    try:
        first = await limiter.check_and_consume(
            scope=scope,
            subject=subject,
            max_requests=1,
            window_seconds=60,
        )
        assert first.allowed is True
        # 将剩余寿命缩短至 300ms（旧 TTL 脚本会四舍五入为 0 并误重置回 60s）
        await client._client.pexpire(key, 300)
        second = await limiter.check_and_consume(
            scope=scope,
            subject=subject,
            max_requests=1,
            window_seconds=60,
        )
        assert second.allowed is False
        assert second.retry_after == 1
        remaining_ms = await client._client.pttl(key)
        assert remaining_ms <= 500
    finally:
        await client.delete(key)
        await client.close()


async def test_admin_self_lock_protection_concurrent_admins_and_admin_audits(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """A-P0-01, A-P1-06, A-P1-14, A-P2-01: 防自停用/自降权/并发互停、管理审计与缓存失效。"""
    users = await _seed_actors(async_mysql_session)
    settings = _test_settings(mysql_test_settings, rate_limit_enabled=False)
    application = create_app(settings)

    async with application.router.lifespan_context(application):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            h_admin1 = _bearer(settings, users["admin1"])
            h_admin2 = _bearer(settings, users["admin2"])

            # 管理员不能停用自己或撤销自身 admin 角色
            self_disable = await client.patch(
                f"/api/v1/users/{users['admin1'].id}/status",
                headers=h_admin1,
                json={"is_active": False},
            )
            assert self_disable.status_code == 409

            self_demote = await client.put(
                f"/api/v1/users/{users['admin1'].id}/roles",
                headers=h_admin1,
                json={"roles": ["employee"]},
            )
            assert self_demote.status_code == 409

            # 用户名包含 @ 应被 422 拒绝（A-P2-01）
            bad_username = await client.post(
                "/api/v1/users",
                headers=h_admin1,
                json={
                    "username": "bad@name",
                    "email": "valid@example.com",
                    "initial_password": "ValidPassword2026!",
                    "role_code": "employee",
                },
            )
            assert bad_username.status_code == 422

            # 先预热技术员统计缓存，随后新建技术员必须失效统计缓存（A-P1-14）
            warm1 = await client.get("/api/v1/statistics/technicians", headers=h_admin1)
            warm2 = await client.get("/api/v1/statistics/technicians", headers=h_admin1)
            assert warm1.headers["X-Cache"] == "MISS"
            assert warm2.headers["X-Cache"] == "HIT"

            created_tech = await client.post(
                "/api/v1/users",
                headers=h_admin1,
                json={
                    "username": "tech-new-01",
                    "email": "tech-new-01@example.com",
                    "initial_password": "ValidPassword2026!",
                    "role_code": "technician",
                },
            )
            assert created_tech.status_code == 201
            after_tech_create = await client.get("/api/v1/statistics/technicians", headers=h_admin1)
            assert after_tech_create.headers["X-Cache"] == "MISS"
            assert any(i["username"] == "tech-new-01" for i in after_tech_create.json()["items"])

            # 两个活跃管理员并发互相停用：行锁保护下至多成功 1 个，系统至少保留 1 位活跃管理员
            race = await asyncio.gather(
                client.patch(
                    f"/api/v1/users/{users['admin2'].id}/status",
                    headers=h_admin1,
                    json={"is_active": False},
                ),
                client.patch(
                    f"/api/v1/users/{users['admin1'].id}/status",
                    headers=h_admin2,
                    json={"is_active": False},
                ),
            )
            assert sorted(r.status_code for r in race) == [200, 409]

            # 使用幸存管理员验证管理员操作审计日志均已落库且不含明文密码
            survivor_headers = h_admin1 if race[0].status_code == 200 else h_admin2
            reset_resp = await client.post(
                f"/api/v1/users/{users['emp1'].id}/password-reset",
                headers=survivor_headers,
                json={"temporary_password": "ResetTempPassword2026!"},
            )
            assert reset_resp.status_code == 200

            audits = await client.get(
                "/api/v1/audit-logs",
                params={"page_size": 50},
                headers=survivor_headers,
            )
            assert audits.status_code == 200
            actions = {item["action"] for item in audits.json()["items"]}
            assert {"user.created", "user.status_changed", "user.password_reset"}.issubset(actions)
            assert "ResetTempPassword2026!" not in audits.text


async def test_concurrent_cancel_vs_claim_and_resolve_sla_consistency(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """综合真实 MySQL 回归：并发取消/领取、停用 SLA、软删幂等重放、解决通知与刷新。"""
    users = await _seed_actors(async_mysql_session)
    settings = _test_settings(mysql_test_settings, rate_limit_enabled=False)
    application = create_app(settings)

    async with application.router.lifespan_context(application):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            h_admin = _bearer(settings, users["admin1"])
            h_emp = _bearer(settings, users["emp1"])
            h_tech1 = _bearer(settings, users["tech1"])
            h_tech2 = _bearer(settings, users["tech2"])

            # A-P2-03: 标题含换行符返回 422
            bad_title = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": f"idem-newline-{uuid.uuid4()}"},
                json={
                    "title": "非法\r\n换行标题",
                    "description": "描述",
                    "ticket_type": "fault",
                    "priority": "low",
                },
            )
            assert bad_title.status_code == 422

            # A-P1-07: 创建并停用 (software, low) SLA 规则后，新建工单 sla 必须为 None
            disabled_rule = await client.post(
                "/api/v1/sla-rules",
                headers=h_admin,
                json={
                    "ticket_type": "software",
                    "priority": "low",
                    "response_minutes": 120,
                    "resolution_minutes": 1440,
                    "warning_before_minutes": 30,
                    "is_enabled": False,
                },
            )
            assert disabled_rule.status_code == 201
            no_sla_ticket = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": f"idem-nosla-{uuid.uuid4()}"},
                json={
                    "title": "停用 SLA 规则的软件申请",
                    "description": "验证不再静默回落默认 SLA",
                    "ticket_type": "software",
                    "priority": "low",
                },
            )
            assert no_sla_ticket.status_code == 201
            assert no_sla_ticket.json()["sla"] is None

            # A-P0-03: 员工 cancel 与技术员 claim 并发竞争，只能有一个成功
            race_ticket = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": f"idem-race-cc-{uuid.uuid4()}"},
                json={
                    "title": "并发取消与领取竞争工单",
                    "description": "验证终态绝不带处理人",
                    "ticket_type": "fault",
                    "priority": "high",
                },
            )
            race_tid = race_ticket.json()["id"]
            cc_res = await asyncio.gather(
                client.post(f"/api/v1/tickets/{race_tid}/cancel", headers=h_emp),
                client.post(f"/api/v1/tickets/{race_tid}/claim", headers=h_tech1),
            )
            assert sorted(r.status_code for r in cc_res) == [200, 409]
            final_race = (await client.get(f"/api/v1/tickets/{race_tid}", headers=h_admin)).json()
            if final_race["status"] == "cancelled":
                assert final_race["assignee"] is None
            else:
                assert final_race["status"] == "assigned"
                assert final_race["assignee"]["id"] == users["tech1"].id

            # A-P1-13: 软删工单后同幂等键重放返回 409（不返回 404 且不泄露"已归档"）
            del_key = f"idem-softdel-{uuid.uuid4()}"
            del_ticket = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": del_key},
                json={
                    "title": "软删后重放验证",
                    "description": "验证返回 409",
                    "ticket_type": "fault",
                    "priority": "medium",
                },
            )
            del_tid = del_ticket.json()["id"]
            assert (
                await client.request(
                    "DELETE",
                    f"/api/v1/tickets/{del_tid}",
                    headers=h_admin,
                    json={"reason": "清理测试工单"},
                )
            ).status_code == 204
            replay_after_del = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": del_key},
                json={
                    "title": "软删后重放验证",
                    "description": "验证返回 409",
                    "ticket_type": "fault",
                    "priority": "medium",
                },
            )
            assert replay_after_del.status_code == 409
            assert "归档" not in replay_after_del.text

            # A-P1-10/A-P1-16/A-P2-07: claim/404 隔离、resolve 刷新 SLA 及 close 通知处理人
            wf_ticket = await client.post(
                "/api/v1/tickets",
                headers={**h_emp, "Idempotency-Key": f"idem-wf-{uuid.uuid4()}"},
                json={
                    "title": "通知与解决响应一致性验证",
                    "description": "验证领取/解决/关闭通知与 sla 字段刷新",
                    "ticket_type": "fault",
                    "priority": "urgent",
                },
            )
            wf_tid = wf_ticket.json()["id"]
            assert (
                await client.post(f"/api/v1/tickets/{wf_tid}/claim", headers=h_tech1)
            ).status_code == 200

            # A-P2-07: tech2 对已归 tech1 的不可见工单调用 claim 必须返回 404（非 409）
            assert (
                await client.post(f"/api/v1/tickets/{wf_tid}/claim", headers=h_tech2)
            ).status_code == 404

            assert (
                await client.post(f"/api/v1/tickets/{wf_tid}/start", headers=h_tech1)
            ).status_code == 200

            resolved = await client.post(
                f"/api/v1/tickets/{wf_tid}/resolve",
                headers=h_tech1,
                json={"summary": "已直接完成修复并验证通过"},
            )
            assert resolved.status_code == 200
            resolved_body = resolved.json()
            assert resolved_body["first_resolved_at"] is not None
            assert resolved_body["sla"]["first_resolved_at"] == resolved_body["first_resolved_at"]
            assert resolved_body["sla"]["first_response_at"] == resolved_body["first_response_at"]

            # 解决说明已落库为公开处理记录
            comments_resp = await client.get(f"/api/v1/tickets/{wf_tid}/comments", headers=h_emp)
            assert any(
                "已直接完成修复并验证通过" in c["content"] for c in comments_resp.json()["items"]
            )

            # 关闭后应通知处理人 tech1，且此前 claim 与 resolve 已通知提交人 emp1
            assert (
                await client.post(
                    f"/api/v1/tickets/{wf_tid}/close",
                    headers=h_emp,
                    json={"reason": "验收通过"},
                )
            ).status_code == 200

            emp_notif_types = {
                n["notification_type"]
                for n in (await client.get("/api/v1/notifications", headers=h_emp)).json()["items"]
                if n["ticket_id"] == wf_tid
            }
            tech_notif_types = {
                n["notification_type"]
                for n in (await client.get("/api/v1/notifications", headers=h_tech1)).json()[
                    "items"
                ]
                if n["ticket_id"] == wf_tid
            }
            assert {"ticket_claimed", "ticket_resolved"}.issubset(emp_notif_types)
            assert "ticket_closed" in tech_notif_types


def test_seed_does_not_regrant_revoked_roles_and_sla_scan_skips_pending_confirmation(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    """A-P1-15 & A-P1-08: Seed 重启不恢复已撤销角色；SLA 扫描跳过待确认工单。"""
    settings = _test_settings(mysql_test_settings, demo_seed_enabled=True)
    seed_initial_accounts(sync_mysql_session, settings)

    tech1 = sync_mysql_session.scalar(select(User).where(User.username == "tech1"))
    tech_role = sync_mysql_session.scalar(select(Role).where(Role.code == "technician"))
    assert tech1 is not None and tech_role is not None

    # 模拟管理员撤销 tech1 的 technician 角色后容器重启再次执行 Seed
    link = sync_mysql_session.scalar(
        select(UserRole).where(UserRole.user_id == tech1.id, UserRole.role_id == tech_role.id),
    )
    assert link is not None
    sync_mysql_session.delete(link)
    sync_mysql_session.commit()

    seed_initial_accounts(sync_mysql_session, settings)
    remaining_roles = set(
        sync_mysql_session.scalars(
            select(Role.code)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == tech1.id),
        ).all(),
    )
    assert "technician" not in remaining_roles

    # pending_confirmation 工单即使响应为空且超过响应截止也不再被 SLA 扫描告警
    emp1 = sync_mysql_session.scalar(select(User).where(User.username == "employee1"))
    assert emp1 is not None
    base_time = datetime(2026, 11, 27, 8, 0, 0)
    t_pending_conf = Ticket(
        submitted_by_id=emp1.id,
        assignee_id=tech1.id,
        ticket_type="fault",
        priority="urgent",
        status="pending_confirmation",
        title="已解决待确认不应继续触发 SLA 扫描",
        description="desc",
        first_resolved_at=base_time + timedelta(minutes=25),
        resolved_at=base_time + timedelta(minutes=25),
        created_at=base_time,
        updated_at=base_time + timedelta(minutes=25),
    )
    sync_mysql_session.add(t_pending_conf)
    sync_mysql_session.flush()
    sync_mysql_session.add(
        TicketSla(
            ticket_id=t_pending_conf.id,
            sla_rule_id=None,
            response_due_at=base_time + timedelta(minutes=15),
            resolution_due_at=base_time + timedelta(minutes=60),
            warning_before_minutes=5,
            first_response_at=None,
            first_resolved_at=base_time + timedelta(minutes=25),
        ),
    )
    sync_mysql_session.commit()

    sender = InMemoryMailSender()
    summary = scan_sla_deadlines_sync(
        sync_mysql_session,
        settings,
        now=base_time + timedelta(minutes=30),
        mail_sender=sender,
    )
    assert summary.scanned_tickets == 0
    assert summary.events_created == 0
    assert len(sender.sent_messages) == 0


async def test_unresponded_but_resolved_past_response_due_is_not_sla_met(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """A-P1-08: 未公开回复且已超响应时限的工单解决后，统计不得算作 100% 达标。"""
    users = await _seed_actors(async_mysql_session)
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    created = now - timedelta(hours=2)
    ticket = Ticket(
        submitted_by_id=users["emp1"].id,
        assignee_id=users["tech1"].id,
        ticket_type="fault",
        priority="urgent",
        status="pending_confirmation",
        title="未响应但超时后才解决的工单",
        description="desc",
        first_response_at=None,
        first_resolved_at=created + timedelta(minutes=40),
        resolved_at=created + timedelta(minutes=40),
        created_at=created,
        updated_at=created + timedelta(minutes=40),
    )
    async_mysql_session.add(ticket)
    await async_mysql_session.flush()
    async_mysql_session.add(
        TicketSla(
            ticket_id=ticket.id,
            sla_rule_id=None,
            response_due_at=created + timedelta(minutes=15),
            resolution_due_at=created + timedelta(minutes=120),
            warning_before_minutes=5,
            first_response_at=None,
            first_resolved_at=created + timedelta(minutes=40),
        ),
    )
    await async_mysql_session.commit()

    settings = _test_settings(mysql_test_settings, rate_limit_enabled=False)
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://testserver",
        ) as client:
            resp = await client.get(
                "/api/v1/statistics/tickets",
                headers=_bearer(settings, users["admin1"]),
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["response_sla_total"] == 1
            assert data["response_sla_met"] == 0
            assert data["response_sla_compliance_rate"] == 0.0
            assert data["sla_evaluated_tickets"] == 1
            assert data["sla_met_tickets"] == 0
            assert data["sla_compliance_rate"] == 0.0
            assert data["overdue_count"] == 1
