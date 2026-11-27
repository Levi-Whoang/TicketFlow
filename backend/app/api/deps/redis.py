"""FastAPI Redis 客户端与接口限流请求依赖。"""

from __future__ import annotations

import ipaddress
import logging
from time import monotonic

from fastapi import Request

from app.config import Settings
from app.core.errors import RateLimitExceededError
from app.infrastructure.rate_limiter import InMemoryRateLimiter, RedisRateLimiter
from app.infrastructure.redis_client import AsyncRedisClient

logger = logging.getLogger("ticketflow.ratelimit")

_REDIS_FAILURE_COOLDOWN_SECONDS = 5.0


def get_redis_client(request: Request) -> AsyncRedisClient | None:
    """从应用状态获取共享异步 Redis 客户端。"""
    client = getattr(request.app.state, "redis_client", None)
    return client if isinstance(client, AsyncRedisClient) else None


def _get_fallback_limiter(request: Request) -> InMemoryRateLimiter:
    limiter = getattr(request.app.state, "fallback_rate_limiter", None)
    if not isinstance(limiter, InMemoryRateLimiter):
        limiter = InMemoryRateLimiter()
        request.app.state.fallback_rate_limiter = limiter
    return limiter


def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    candidate = raw.strip()
    if not candidate:
        return None
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_trusted_proxy(
    host: str,
    trusted_cidrs: list[str],
) -> bool:
    ip_obj = _parse_ip(host)
    if ip_obj is None:
        return False
    for cidr in trusted_cidrs:
        try:
            network = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            continue
        if ip_obj in network:
            return True
    return False


def get_client_ip(request: Request) -> str:
    """读取客户端真实来源地址；仅当直连对端属于受信任代理网段时才解析代理转发头。"""
    direct_host = request.client.host if request.client is not None and request.client.host else ""
    if not direct_host:
        return "unknown"

    settings: Settings | None = getattr(request.app.state, "settings", None)
    trusted_cidrs = list(settings.trusted_proxy_cidrs) if settings is not None else []
    if not trusted_cidrs or not _is_trusted_proxy(direct_host, trusted_cidrs):
        return direct_host

    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        hops = [part.strip() for part in xff.split(",") if part.strip()]
        for hop in reversed(hops):
            parsed = _parse_ip(hop)
            if parsed is None:
                continue
            if not _is_trusted_proxy(str(parsed), trusted_cidrs):
                return str(parsed)
        for hop in hops:
            parsed = _parse_ip(hop)
            if parsed is not None:
                return str(parsed)

    real_ip = request.headers.get("x-real-ip", "")
    parsed_real = _parse_ip(real_ip)
    if parsed_real is not None:
        return str(parsed_real)
    return direct_host


async def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    subject: str,
    max_requests: int,
    window_seconds: int,
) -> None:
    """按配置执行 Redis 限流；Redis 不可用时自动在短暂熔断窗口内降级为进程内限流。"""
    settings: Settings = request.app.state.settings
    if not settings.rate_limit_enabled:
        return
    redis_client = get_redis_client(request)
    if redis_client is None:
        _get_fallback_limiter(request).enforce(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        return

    unhealthy_until = float(getattr(request.app.state, "redis_rl_unhealthy_until", 0.0))
    now = monotonic()
    if now < unhealthy_until:
        _get_fallback_limiter(request).enforce(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        return

    limiter = RedisRateLimiter(redis_client)
    try:
        await limiter.enforce(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
    except RateLimitExceededError:
        raise
    except Exception:
        request.app.state.redis_rl_unhealthy_until = now + _REDIS_FAILURE_COOLDOWN_SECONDS
        logger.warning("Redis 限流检查异常，已降级为进程内限流: scope=%s", scope)
        _get_fallback_limiter(request).enforce(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )


async def enforce_login_rate_limit(request: Request) -> None:
    """登录接口按客户端真实来源 IP 限流，防止暴力枚举且互不误伤。"""
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request,
        scope="auth_login",
        subject=f"ip:{get_client_ip(request)}",
        max_requests=settings.rate_limit_login_max_requests,
        window_seconds=settings.rate_limit_login_window_seconds,
    )


async def enforce_login_identifier_rate_limit(request: Request, *, identifier: str) -> None:
    """登录接口按归一化登录账号维度辅助限流，防止分布式撞库。"""
    settings: Settings = request.app.state.settings
    normalized = identifier.strip().lower()
    await enforce_rate_limit(
        request,
        scope="auth_login_identifier",
        subject=f"id:{normalized}",
        max_requests=settings.rate_limit_login_identifier_max_requests,
        window_seconds=settings.rate_limit_login_identifier_window_seconds,
    )


async def enforce_password_change_rate_limit(request: Request, *, user_id: int) -> None:
    """改密接口按认证用户与来源 IP 双维度限流，防止旧密码爆破与 Argon2id 资源耗尽。"""
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request,
        scope="auth_password_change_user",
        subject=f"user:{user_id}",
        max_requests=settings.rate_limit_password_change_max_requests,
        window_seconds=settings.rate_limit_password_change_window_seconds,
    )
    await enforce_rate_limit(
        request,
        scope="auth_password_change_ip",
        subject=f"ip:{get_client_ip(request)}",
        max_requests=settings.rate_limit_password_change_max_requests * 2,
        window_seconds=settings.rate_limit_password_change_window_seconds,
    )


async def enforce_ticket_create_rate_limit(request: Request, *, user_id: int) -> None:
    """建单接口按当前认证用户 ID 限流。"""
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request,
        scope="ticket_create",
        subject=f"user:{user_id}",
        max_requests=settings.rate_limit_ticket_create_max_requests,
        window_seconds=settings.rate_limit_ticket_create_window_seconds,
    )


async def enforce_comment_create_rate_limit(request: Request, *, user_id: int) -> None:
    """评论接口按当前认证用户 ID 限流。"""
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request,
        scope="ticket_comment",
        subject=f"user:{user_id}",
        max_requests=settings.rate_limit_comment_create_max_requests,
        window_seconds=settings.rate_limit_comment_create_window_seconds,
    )
