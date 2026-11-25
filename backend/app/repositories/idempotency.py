"""幂等记录异步数据访问仓库（不主动提交业务事务）。"""

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IdempotencyRecord


class IdempotencyRepository:
    """封装用户级幂等记录查询与过期删除。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_user_and_key(
        self,
        user_id: int,
        idempotency_key: str,
    ) -> IdempotencyRecord | None:
        """按用户与幂等键查找已有记录。"""
        result = await self._session.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.idempotency_key == idempotency_key,
            ),
        )
        return result.scalar_one_or_none()

    async def delete_expired_for_user_and_key(
        self,
        user_id: int,
        idempotency_key: str,
        *,
        now: datetime,
    ) -> int:
        """删除同一用户同一键已过期的历史记录，释放唯一键以便重建。"""
        result = await self._session.execute(
            delete(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.expires_at <= now,
            ),
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def delete_expired_records(self, *, now: datetime) -> int:
        """批量删除所有已过期的幂等记录。"""
        result = await self._session.execute(
            delete(IdempotencyRecord).where(IdempotencyRecord.expires_at <= now),
        )
        return int(getattr(result, "rowcount", 0) or 0)
