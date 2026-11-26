"""站内通知数据访问仓库（不主动提交业务事务）。"""

from datetime import datetime

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification


class NotificationRepository:
    """封装本人通知列表、未读计数与已读标记操作。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_recipient(
        self,
        recipient_id: int,
        *,
        is_read: bool | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Notification], int, int]:
        """按创建时间倒序与 ID 稳定分页返回本人通知、筛选总数和总未读数。"""
        conditions: list[ColumnElement[bool]] = [
            Notification.recipient_id == recipient_id,
        ]
        if is_read is not None:
            conditions.append(Notification.is_read == is_read)

        total = await self._session.scalar(
            select(func.count()).select_from(Notification).where(*conditions),
        )
        unread_count = await self._session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.recipient_id == recipient_id,
                Notification.is_read.is_(False),
            ),
        )
        rows = await self._session.scalars(
            select(Notification)
            .where(*conditions)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size),
        )
        return list(rows.all()), int(total or 0), int(unread_count or 0)

    async def get_for_recipient(
        self,
        notification_id: int,
        recipient_id: int,
    ) -> Notification | None:
        """只允许按本人 ID 加载通知，他人通知返回 None。"""
        result = await self._session.execute(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.recipient_id == recipient_id,
            ),
        )
        return result.scalar_one_or_none()

    async def mark_all_read(self, recipient_id: int, *, now: datetime) -> int:
        """将当前用户全部未读通知批量标记为已读。"""
        result = await self._session.execute(
            update(Notification)
            .where(
                Notification.recipient_id == recipient_id,
                Notification.is_read.is_(False),
            )
            .values(is_read=True, read_at=now)
            .execution_options(synchronize_session=False),
        )
        return int(getattr(result, "rowcount", 0) or 0)
