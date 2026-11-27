"""站内通知集中创建与个人已读管理服务。"""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ResourceNotFoundError
from app.domain.notifications import NotificationType
from app.models import Notification, User
from app.repositories.notifications import NotificationRepository


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def append_notification(
    session: AsyncSession,
    *,
    recipient_id: int,
    ticket_id: int,
    notification_type: NotificationType | str,
    title: str,
    content: str,
) -> Notification:
    """在调用方业务事务内集中创建一条站内通知，不单独提交。"""
    resolved_type = NotificationType(notification_type).value
    entry = Notification(
        recipient_id=recipient_id,
        ticket_id=ticket_id,
        notification_type=resolved_type,
        title=title[:200],
        content=content,
        is_read=False,
        read_at=None,
    )
    session.add(entry)
    return entry


async def list_my_notifications(
    session: AsyncSession,
    actor: User,
    *,
    is_read: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Notification], int, int]:
    """查询当前登录用户的通知列表、筛选总数和未读数。"""
    return await NotificationRepository(session).list_for_recipient(
        actor.id,
        is_read=is_read,
        page=page,
        page_size=page_size,
    )


async def mark_notification_read(
    session: AsyncSession,
    actor: User,
    notification_id: int,
) -> Notification:
    """仅允许接收人标记本人单条通知为已读；他人通知返回 404。"""
    repo = NotificationRepository(session)
    entry = await repo.get_for_recipient(notification_id, actor.id)
    if entry is None:
        raise ResourceNotFoundError("通知不存在")
    if not entry.is_read:
        entry.is_read = True
        entry.read_at = _utc_now_naive()
        await session.commit()
    return entry


async def mark_all_notifications_read(
    session: AsyncSession,
    actor: User,
) -> int:
    """将当前登录用户的全部未读通知标记为已读。"""
    updated = await NotificationRepository(session).mark_all_read(
        actor.id,
        now=_utc_now_naive(),
    )
    await session.commit()
    return updated
