"""管理员只读审计日志查询 HTTP 路由。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_admin_user
from app.api.deps.database import get_async_session
from app.api.schemas.audit_logs import (
    AuditLogFilterParams,
    AuditLogItemResponse,
    AuditLogListResponse,
)
from app.api.schemas.users import PaginationResponse
from app.core.errors import ErrorResponse
from app.models import User
from app.repositories.audit_logs import AuditLogFilters
from app.services.audit_logs import list_audit_logs

router = APIRouter(
    prefix="/api/v1/audit-logs",
    tags=["审计日志"],
    responses={
        401: {"model": ErrorResponse, "description": "未登录或令牌失效"},
        403: {"model": ErrorResponse, "description": "仅管理员可查询审计日志"},
    },
)


@router.get(
    "",
    response_model=AuditLogListResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员只读查询审计日志",
    description=(
        "支持按工单 ID、操作人 ID、动作代码和创建时间筛选，"
        "按时间与 ID 倒序稳定分页，不提供任何修改或删除入口。"
    ),
    responses={
        422: {"model": ErrorResponse, "description": "分页、动作枚举或时间范围校验失败"},
    },
)
async def list_audit_logs_endpoint(
    query: Annotated[AuditLogFilterParams, Query()],
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> AuditLogListResponse:
    """分页查询关键业务操作的只读持久审计记录。"""
    filters = AuditLogFilters(
        page=query.page,
        page_size=query.page_size,
        ticket_id=query.ticket_id,
        actor_id=query.actor_id,
        action=query.action.value if query.action is not None else None,
        created_from=query.created_from,
        created_to=query.created_to,
    )
    entries, total = await list_audit_logs(session, actor, filters)
    return AuditLogListResponse(
        items=[AuditLogItemResponse.from_audit_log(entry) for entry in entries],
        pagination=PaginationResponse.create(query.page, query.page_size, total),
    )
