"""基于 Redis 原子 Lua 脚本与进程内降级桶的固定窗口接口限流器。"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from threading import Lock
from time import monotonic

from app.core.errors import RateLimitExceededError
from app.infrastructure.redis_client import AsyncRedisClient, RedisKeys

_FIXED_WINDOW_LUA = """
local window_ms = tonumber(ARGV[1]) * 1000
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("PEXPIRE", KEYS[1], window_ms)
end
local pttl = redis.call("PTTL", KEYS[1])
if pttl == -1 then
    pttl = window_ms
    redis.call("PEXPIRE", KEYS[1], pttl)
elseif pttl < 0 then
    pttl = 1
end
local ttl = math.ceil(pttl / 1000)
if ttl < 1 then
    ttl = 1
end
return {current, ttl}
"""


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """单次限流判定结果。"""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class InMemoryRateLimiter:
    """Redis 不可用时的进程内固定窗口降级限流器，避免暴力防护静默失效。"""

    def __init__(self, *, max_entries: int = 10000) -> None:
        self._lock = Lock()
        self._buckets: dict[str, tuple[int, float]] = {}
        self._max_entries = max_entries

    def check_and_consume(
        self,
        *,
        scope: str,
        subject: str,
        max_requests: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        key = RedisKeys.rate_limit(scope, subject)
        now = monotonic()
        with self._lock:
            if len(self._buckets) >= self._max_entries:
                expired = [k for k, (_count, exp) in self._buckets.items() if exp <= now]
                for k in expired:
                    self._buckets.pop(k, None)
                if len(self._buckets) >= self._max_entries:
                    self._buckets.clear()

            entry = self._buckets.get(key)
            if entry is None or entry[1] <= now:
                expires_at = now + float(window_seconds)
                current = 1
            else:
                current = entry[0] + 1
                expires_at = entry[1]
            self._buckets[key] = (current, expires_at)

        remaining_seconds = max(1, ceil(expires_at - now))
        allowed = current <= max_requests
        remaining = max(0, max_requests - current)
        return RateLimitDecision(
            allowed=allowed,
            limit=max_requests,
            remaining=remaining,
            retry_after=0 if allowed else remaining_seconds,
        )

    def enforce(
        self,
        *,
        scope: str,
        subject: str,
        max_requests: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        decision = self.check_and_consume(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        if not decision.allowed:
            raise RateLimitExceededError(retry_after=decision.retry_after)
        return decision


class RedisRateLimiter:
    """使用 Redis 原子计数与 TTL 实现按作用域和主体隔离的限流器。"""

    def __init__(self, redis_client: AsyncRedisClient) -> None:
        self._redis = redis_client

    async def check_and_consume(
        self,
        *,
        scope: str,
        subject: str,
        max_requests: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        """消耗 1 次配额并返回是否放行及建议重试秒数。"""
        key = RedisKeys.rate_limit(scope, subject)
        raw = await self._redis.eval_script(
            _FIXED_WINDOW_LUA,
            keys=[key],
            args=[window_seconds],
        )
        current = int(raw[0])
        ttl = max(1, int(raw[1]))
        allowed = current <= max_requests
        remaining = max(0, max_requests - current)
        return RateLimitDecision(
            allowed=allowed,
            limit=max_requests,
            remaining=remaining,
            retry_after=0 if allowed else ttl,
        )

    async def enforce(
        self,
        *,
        scope: str,
        subject: str,
        max_requests: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        """执行限流检查；超出阈值时抛出 429 异常并附带 Retry-After。"""
        decision = await self.check_and_consume(
            scope=scope,
            subject=subject,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        if not decision.allowed:
            raise RateLimitExceededError(retry_after=decision.retry_after)
        return decision
