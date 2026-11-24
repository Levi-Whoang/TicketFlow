"""工单提交、查询、编辑、取消、拒绝、软删除与评论 HTTP 路由。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_admin_user, get_api_user, get_employee_user
from app.api.deps.database import get_async_session
from app.api.schemas.tickets import (
    CommentCreateRequest,
    CommentListResponse,
    CommentResponse,
    TicketCancelRequest,
    TicketCreateRequest,
    TicketDetailResponse,
    TicketFilterParams,
    TicketListResponse,
    TicketPriorityUpdateRequest,
    TicketRejectRequest,
    TicketSoftDeleteRequest,
    TicketSummaryResponse,
    TicketUpdateRequest,
)
from app.api.schemas.users import PaginationResponse
from app.core.errors import ErrorResponse
from app.models import User
from app.repositories.tickets import TicketListFilters
from app.services.tickets import (
    add_ticket_comment,
    adjust_ticket_priority,
    cancel_ticket,
    create_ticket,
    get_visible_ticket,
    list_ticket_comments,
    list_tickets,
    reject_ticket,
    soft_delete_ticket,
    update_ticket_before_assignment,
)

router = APIRouter(
    prefix="/api/v1/tickets",
    tags=["工单"],
    responses={
        401: {
            "model": ErrorResponse,
            "description": "未登录、令牌无效或令牌已失效",
        },
        403: {
            "model": ErrorResponse,
            "description": "角色权限不足、非本人所有权或首次改密令牌受限",
        },
    },
)


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


@router.post(
    "",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建工单",
    responses={
        422: {"model": ErrorResponse, "description": "标题、描述或枚举参数校验失败"},
    },
)
async def create_ticket_endpoint(
    body: TicketCreateRequest,
    request: Request,
    actor: Annotated[User, Depends(get_employee_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """由当前登录员工提交新工单，初始状态固定为待受理（`pending_acceptance`）。"""
    ticket = await create_ticket(
        session,
        actor,
        title=body.title,
        description=body.description,
        ticket_type=body.ticket_type,
        priority=body.priority,
        request_id=_request_id(request),
    )
    return TicketDetailResponse.from_ticket(ticket)


@router.get(
    "",
    response_model=TicketListResponse,
    status_code=status.HTTP_200_OK,
    summary="按权限分页查询、筛选与排序工单",
    responses={
        422: {
            "model": ErrorResponse,
            "description": "分页越界、非法枚举、时间缺少时区或起止范围倒置",
        },
    },
)
async def list_tickets_endpoint(
    query: Annotated[TicketFilterParams, Query()],
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketListResponse:
    """员工仅见本人工单，技术员可见待领取池及负责/本人工单，管理员可见全部未删除工单。"""
    filters = TicketListFilters(
        page=query.page,
        page_size=query.page_size,
        status=query.status.value if query.status is not None else None,
        ticket_type=query.ticket_type.value if query.ticket_type is not None else None,
        priority=query.priority.value if query.priority is not None else None,
        assignee_id=query.assignee_id,
        created_from=query.created_from,
        created_to=query.created_to,
        updated_from=query.updated_from,
        updated_to=query.updated_to,
        keyword=query.keyword,
        sort_by=query.sort_by,
        sort_order=query.sort_order,
    )
    tickets, total = await list_tickets(session, actor, filters)
    return TicketListResponse(
        items=[TicketSummaryResponse.from_ticket(item) for item in tickets],
        pagination=PaginationResponse.create(query.page, query.page_size, total),
    )


@router.get(
    "/{ticket_id}",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="查询工单详情",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在、已软删除或对当前用户不可见"},
    },
)
async def get_ticket_endpoint(
    ticket_id: int,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """按当前用户角色与所有权返回工单详情。"""
    ticket = await get_visible_ticket(session, actor, ticket_id)
    return TicketDetailResponse.from_ticket(ticket)


@router.patch(
    "/{ticket_id}",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="分配前编辑本人工单",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "工单已分配或进入终态，禁止编辑"},
        422: {"model": ErrorResponse, "description": "请求参数校验失败"},
    },
)
async def update_ticket_endpoint(
    ticket_id: int,
    body: TicketUpdateRequest,
    request: Request,
    actor: Annotated[User, Depends(get_employee_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """仅提交人可在待受理且未分配状态下修改标题、描述、类型和建议优先级。"""
    ticket = await update_ticket_before_assignment(
        session,
        actor,
        ticket_id,
        title=body.title,
        description=body.description,
        ticket_type=body.ticket_type,
        priority=body.priority,
        request_id=_request_id(request),
    )
    return TicketDetailResponse.from_ticket(ticket)


@router.patch(
    "/{ticket_id}/priority",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员调整工单优先级",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或已软删除"},
        409: {"model": ErrorResponse, "description": "终态工单不允许调整优先级"},
        422: {"model": ErrorResponse, "description": "优先级枚举或原因校验失败"},
    },
)
async def adjust_ticket_priority_endpoint(
    ticket_id: int,
    body: TicketPriorityUpdateRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """管理员调整活动工单优先级，原因与变更前后值写入审计日志。"""
    ticket = await adjust_ticket_priority(
        session,
        actor,
        ticket_id,
        priority=body.priority,
        reason=body.reason,
        request_id=_request_id(request),
    )
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/cancel",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="提交员工取消待受理工单",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "工单已分配或非待受理状态，禁止取消"},
    },
)
async def cancel_ticket_endpoint(
    ticket_id: int,
    request: Request,
    actor: Annotated[User, Depends(get_employee_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    body: TicketCancelRequest | None = None,
) -> TicketDetailResponse:
    """仅提交员工可主动撤回尚未分配处理人的待受理工单。"""
    ticket = await cancel_ticket(
        session,
        actor,
        ticket_id,
        reason=body.reason if body is not None else None,
        request_id=_request_id(request),
    )
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/reject",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员拒绝待受理工单",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或已软删除"},
        409: {"model": ErrorResponse, "description": "仅未分配的待受理工单允许拒绝"},
        422: {"model": ErrorResponse, "description": "缺少拒绝原因"},
    },
)
async def reject_ticket_endpoint(
    ticket_id: int,
    body: TicketRejectRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """管理员填写原因后拒绝待受理工单。"""
    ticket = await reject_ticket(
        session,
        actor,
        ticket_id,
        reason=body.reason,
        request_id=_request_id(request),
    )
    return TicketDetailResponse.from_ticket(ticket)


@router.delete(
    "/{ticket_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="管理员软删除异常工单",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或已被软删除"},
        422: {"model": ErrorResponse, "description": "缺少软删除原因"},
    },
)
async def soft_delete_ticket_endpoint(
    ticket_id: int,
    body: TicketSoftDeleteRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> Response:
    """管理员填写原因后软删除异常工单，普通查询自动排除且审计完整留痕。"""
    await soft_delete_ticket(
        session,
        actor,
        ticket_id,
        reason=body.reason,
        request_id=_request_id(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{ticket_id}/comments",
    response_model=CommentListResponse,
    status_code=status.HTTP_200_OK,
    summary="按权限查询工单回复与内部备注",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
    },
)
async def list_ticket_comments_endpoint(
    ticket_id: int,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CommentListResponse:
    """员工仅可见公开回复；当前处理人与管理员可见公开回复及内部备注。"""
    comments, total = await list_ticket_comments(
        session,
        actor,
        ticket_id,
        page=page,
        page_size=page_size,
    )
    return CommentListResponse(
        items=[CommentResponse.from_comment(item) for item in comments],
        pagination=PaginationResponse.create(page, page_size, total),
    )


@router.post(
    "/{ticket_id}/comments",
    response_model=CommentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="添加公开回复或内部备注",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "终态工单或待受理状态不允许对应评论动作"},
        422: {"model": ErrorResponse, "description": "评论内容或可见性枚举校验失败"},
    },
)
async def create_ticket_comment_endpoint(
    ticket_id: int,
    body: CommentCreateRequest,
    request: Request,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> CommentResponse:
    """向活动状态工单添加员工可见回复或内部处理备注。"""
    comment = await add_ticket_comment(
        session,
        actor,
        ticket_id,
        content=body.content,
        visibility=body.visibility,
        request_id=_request_id(request),
    )
    return CommentResponse.from_comment(comment)
