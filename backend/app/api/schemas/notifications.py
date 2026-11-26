"""站内通知接口请求与响应模型。"""

from datetime import UTC, datetime

from pydantic import BaseModel, field_serializer

from app.api.schemas.users import PaginationResponse
from app.domain.notifications import NotificationType
from app.models import Notification


def _format_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    else:
        value = value.astimezone(UTC)
    return value.isoformat().replace("+00:00", "Z")


class NotificationResponse(BaseModel):
    """单条站内通知安全响应。"""

    id: int
    recipient_id: int
    ticket_id: int
    notification_type: NotificationType
    title: str
    content: str
    is_read: bool
    read_at: datetime | None
    created_at: datetime

    @classmethod
    def from_notification(cls, entry: Notification) -> "NotificationResponse":
        return cls(
            id=entry.id,
            recipient_id=entry.recipient_id,
            ticket_id=entry.ticket_id,
            notification_type=NotificationType(entry.notification_type),
            title=entry.title,
            content=entry.content,
            is_read=entry.is_read,
            read_at=entry.read_at,
            created_at=entry.created_at,
        )

    @field_serializer("read_at", "created_at")
    def serialize_times(self, value: datetime | None) -> str | None:
        return _format_utc(value)


class NotificationListResponse(BaseModel):
    """个人通知分页列表与未读数响应。"""

    items: list[NotificationResponse]
    unread_count: int
    pagination: PaginationResponse


class NotificationReadAllResponse(BaseModel):
    """批量标记全部通知已读响应。"""

    updated_count: int
