"""FastAPI 异步 Redis 客户端与统一键命名规范。"""

from __future__ import annotations

import hashlib
from typing import Any

from redis.asyncio import Redis


class RedisKeys:
    """集中管理所有业务 Redis 键名，统一前缀且禁止写入敏感明文。"""

    PREFIX = "ticketflow:v1"
    STATS_VERSION_KEY = f"{PREFIX}:stats:version"

    @classmethod
    def _digest(cls, raw: str) -> str:
        """将标识符哈希为定长摘要，避免在键名中保存明文邮箱、IP 或令牌。"""
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    @classmethod
    def ticket_stats(cls, version: int, filter_hash: str) -> str:
        """工单与 SLA 统计缓存键。"""
        return f"{cls.PREFIX}:stats:tickets:v{version}:{filter_hash}"

    @classmethod
    def technician_stats(cls, version: int, filter_hash: str) -> str:
        """技术员负载统计缓存键。"""
        return f"{cls.PREFIX}:stats:technicians:v{version}:{filter_hash}"

    @classmethod
    def rate_limit(cls, scope: str, subject: str) -> str:
        """接口限流计数键（对 subject 做不可逆摘要）。"""
        return f"{cls.PREFIX}:ratelimit:{scope}:{cls._digest(subject)}"


class AsyncRedisClient:
    """FastAPI 专用异步 Redis 客户端封装。"""

    def __init__(self, client: Redis) -> None:
        self._client = client

    @classmethod
    def create(
        cls,
        redis_url: str,
        *,
        socket_connect_timeout: float = 0.5,
        socket_timeout: float = 0.5,
    ) -> AsyncRedisClient:
        """从配置连接串构造异步 Redis 客户端，使用短超时避免阻塞在线请求。"""
        client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=socket_connect_timeout,
            socket_timeout=socket_timeout,
        )
        return cls(client)

    async def ping(self) -> bool:
        """检查 Redis 连通性。"""
        result = await self._client.ping()
        return bool(result)

    async def get(self, key: str) -> str | None:
        """读取字符串键值。"""
        value = await self._client.get(key)
        return str(value) if value is not None else None

    async def set(self, key: str, value: str, *, ex: int) -> None:
        """写入带强制过期时间（秒）的字符串键值。"""
        if ex <= 0:
            raise ValueError("Redis 缓存键必须设置正整数过期时间")
        await self._client.set(key, value, ex=ex)

    async def incr(self, key: str) -> int:
        """原子递增整型计数并返回递增后的值。"""
        value = await self._client.incr(key)
        return int(value)

    async def delete(self, *keys: str) -> int:
        """删除指定键。"""
        if not keys:
            return 0
        deleted = await self._client.delete(*keys)
        return int(deleted)

    async def scan_and_delete(self, pattern: str) -> int:
        """通过游标 SCAN 分批清理匹配前缀的键，避免阻塞 KEYS 命令。"""
        deleted_total = 0
        cursor = 0
        while True:
            cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=100)
            if keys:
                deleted_total += int(await self._client.delete(*keys))
            if cursor == 0:
                break
        return deleted_total

    async def eval_script(
        self,
        script: str,
        *,
        keys: list[str],
        args: list[int | str],
    ) -> Any:
        """在 Redis 服务端原子执行 Lua 脚本。"""
        return await self._client.eval(script, len(keys), *keys, *args)

    async def close(self) -> None:
        """关闭连接池并释放资源。"""
        await self._client.aclose()
