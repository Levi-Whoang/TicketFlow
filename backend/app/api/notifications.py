"""个人站内通知查询与标记已读接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_api_user
from app.api.deps.database import get_async_session
from app.api.schemas.notifications import (
    NotificationListResponse,
    NotificationReadAllResponse,
    NotificationResponse,
)
from app.api.schemas.users import PaginationResponse
from app.core.errors import ErrorResponse
from app.models import User
from app.services.notifications import (
    list_my_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)

router = APIRouter(
    prefix="/api/v1/notifications",
    tags=["站内通知"],
    responses={
        401: {"model": ErrorResponse, "description": "未登录、令牌无效或已失效"},
        403: {"model": ErrorResponse, "description": "首次改密令牌受限"},
    },
)


@router.get(
    "",
    response_model=NotificationListResponse,
    status_code=status.HTTP_200_OK,
    summary="查询本人站内通知和未读数",
)
async def list_notifications_endpoint(
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    is_read: Annotated[bool | None, Query(description="按已读/未读筛选")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> NotificationListResponse:
    """只返回当前登录用户本人的站内通知列表及总未读数。"""
    entries, total, unread_count = await list_my_notifications(
        session,
        actor,
        is_read=is_read,
        page=page,
        page_size=page_size,
    )
    return NotificationListResponse(
        items=[NotificationResponse.from_notification(item) for item in entries],
        unread_count=unread_count,
        pagination=PaginationResponse.create(page, page_size, total),
    )


@router.post(
    "/read-all",
    response_model=NotificationReadAllResponse,
    status_code=status.HTTP_200_OK,
    summary="标记本人全部通知已读",
)
async def mark_all_notifications_read_endpoint(
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> NotificationReadAllResponse:
    """批量将当前登录用户的未读通知标记为已读。"""
    updated_count = await mark_all_notifications_read(session, actor)
    return NotificationReadAllResponse(updated_count=updated_count)


@router.patch(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    status_code=status.HTTP_200_OK,
    summary="标记本人单条通知已读",
    responses={404: {"model": ErrorResponse, "description": "通知不存在或不属于当前用户"}},
)
async def mark_notification_read_endpoint(
    notification_id: int,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> NotificationResponse:
    """标记当前用户本人单条通知为已读。"""
    entry = await mark_notification_read(session, actor, notification_id)
    return NotificationResponse.from_notification(entry)
