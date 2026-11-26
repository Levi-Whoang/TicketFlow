"""统计查询服务与基于 Redis 版本号的 O(1) 缓存失效。"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_user_role_codes
from app.core.errors import AuthorizationError
from app.infrastructure.redis_client import AsyncRedisClient, RedisKeys
from app.models import User
from app.repositories.statistics import (
    StatisticsRepository,
    TechnicianStatsFilters,
    TechnicianWorkloadData,
    TicketStatisticsData,
    TicketStatsFilters,
)

logger = logging.getLogger("ticketflow.statistics")


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _canonical_filter_hash(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]


async def _get_stats_version(redis_client: AsyncRedisClient) -> int:
    raw = await redis_client.get(RedisKeys.STATS_VERSION_KEY)
    if raw is None:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


async def invalidate_statistics_cache(redis_client: AsyncRedisClient | None) -> int | None:
    """工单关键变更提交后递增统计版本号，以 O(1) 成本立即失效全部统计缓存。"""
    if redis_client is None:
        return None
    try:
        return await redis_client.incr(RedisKeys.STATS_VERSION_KEY)
    except Exception:
        logger.warning("统计缓存失效写入 Redis 失败，缓存将在 TTL 到期后自动刷新")
        return None


async def get_ticket_statistics(
    session: AsyncSession,
    actor: User,
    filters: TicketStatsFilters,
    *,
    redis_client: AsyncRedisClient | None = None,
    ttl_seconds: int = 60,
    now: datetime | None = None,
) -> tuple[TicketStatisticsData, bool]:
    """查询工单总量、处理效率与 SLA 统计，命中 Redis 缓存时直接返回。"""
    if "admin" not in get_user_role_codes(actor):
        raise AuthorizationError()

    filter_hash = _canonical_filter_hash(
        {
            "created_from": filters.created_from.astimezone(UTC).isoformat()
            if filters.created_from is not None
            else None,
            "created_to": filters.created_to.astimezone(UTC).isoformat()
            if filters.created_to is not None
            else None,
            "ticket_type": filters.ticket_type,
            "priority": filters.priority,
        },
    )

    cache_key: str | None = None
    if redis_client is not None:
        try:
            version = await _get_stats_version(redis_client)
            cache_key = RedisKeys.ticket_stats(version, filter_hash)
            cached_raw = await redis_client.get(cache_key)
            if cached_raw is not None:
                parsed = json.loads(cached_raw)
                return TicketStatisticsData(**parsed), True
        except Exception:
            logger.warning("读取工单统计 Redis 缓存失败，已回退至 MySQL 查询")
            cache_key = None

    reference_now = now or _utc_now_naive()
    data = await StatisticsRepository(session).get_ticket_statistics(
        filters,
        now=reference_now,
    )

    if redis_client is not None and cache_key is not None:
        try:
            await redis_client.set(
                cache_key,
                json.dumps(asdict(data), separators=(",", ":")),
                ex=ttl_seconds,
            )
        except Exception:
            logger.warning("写入工单统计 Redis 缓存失败，已直接返回数据库结果")

    return data, False


async def get_technician_statistics(
    session: AsyncSession,
    actor: User,
    filters: TechnicianStatsFilters,
    *,
    redis_client: AsyncRedisClient | None = None,
    ttl_seconds: int = 60,
    now: datetime | None = None,
) -> tuple[list[TechnicianWorkloadData], bool]:
    """查询技术员负载与处理效率统计，支持 Redis 缓存与版本号即时失效。"""
    if "admin" not in get_user_role_codes(actor):
        raise AuthorizationError()

    filter_hash = _canonical_filter_hash(
        {
            "created_from": filters.created_from.astimezone(UTC).isoformat()
            if filters.created_from is not None
            else None,
            "created_to": filters.created_to.astimezone(UTC).isoformat()
            if filters.created_to is not None
            else None,
            "ticket_type": filters.ticket_type,
            "include_inactive": filters.include_inactive,
        },
    )

    cache_key: str | None = None
    if redis_client is not None:
        try:
            version = await _get_stats_version(redis_client)
            cache_key = RedisKeys.technician_stats(version, filter_hash)
            cached_raw = await redis_client.get(cache_key)
            if cached_raw is not None:
                parsed = json.loads(cached_raw)
                return [TechnicianWorkloadData(**item) for item in parsed], True
        except Exception:
            logger.warning("读取技术员统计 Redis 缓存失败，已回退至 MySQL 查询")
            cache_key = None

    reference_now = now or _utc_now_naive()
    items = await StatisticsRepository(session).get_technician_workload(
        filters,
        now=reference_now,
    )

    if redis_client is not None and cache_key is not None:
        try:
            await redis_client.set(
                cache_key,
                json.dumps([asdict(item) for item in items], separators=(",", ":")),
                ex=ttl_seconds,
            )
        except Exception:
            logger.warning("写入技术员统计 Redis 缓存失败，已直接返回数据库结果")

    return items, False
