"""FastAPI Redis 客户端与接口限流请求依赖。"""

from __future__ import annotations

import logging

from fastapi import Request

from app.config import Settings
from app.infrastructure.rate_limiter import RedisRateLimiter
from app.infrastructure.redis_client import AsyncRedisClient

logger = logging.getLogger("ticketflow.ratelimit")


def get_redis_client(request: Request) -> AsyncRedisClient | None:
    """从应用状态获取共享异步 Redis 客户端。"""
    client = getattr(request.app.state, "redis_client", None)
    return client if isinstance(client, AsyncRedisClient) else None


def get_client_ip(request: Request) -> str:
    """读取客户端来源地址（不盲信未配置反向代理的伪造头）。"""
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


async def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    subject: str,
    max_requests: int,
    window_seconds: int,
) -> None:
    """按配置执行 Redis 限流；当限流关闭或未初始化 Redis 时放行。"""
    settings: Settings = request.app.state.settings
    if not settings.rate_limit_enabled:
        return
    redis_client = get_redis_client(request)
    if redis_client is None:
        return

    limiter = RedisRateLimiter(redis_client)
    try:
        await limiter.enforce(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
    except Exception as exc:
        from app.core.errors import RateLimitExceededError

        if isinstance(exc, RateLimitExceededError):
            raise
        logger.warning("Redis 限流检查异常，已降级放行: scope=%s", scope)


async def enforce_login_rate_limit(request: Request) -> None:
    """登录接口按客户端来源 IP 限流，防止暴力枚举且互不误伤。"""
    settings: Settings = request.app.state.settings
    await enforce_rate_limit(
        request,
        scope="auth_login",
        subject=f"ip:{get_client_ip(request)}",
        max_requests=settings.rate_limit_login_max_requests,
        window_seconds=settings.rate_limit_login_window_seconds,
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
