"""工单提交、查询、编辑、取消、拒绝、软删除与评论 HTTP 路由。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import (
    get_admin_user,
    get_api_user,
    get_employee_user,
    get_technician_user,
    require_roles,
)
from app.api.deps.database import get_async_session
from app.api.deps.redis import (
    enforce_comment_create_rate_limit,
    enforce_ticket_create_rate_limit,
    get_redis_client,
)
from app.api.schemas.tickets import (
    CommentCreateRequest,
    CommentListResponse,
    CommentResponse,
    TicketAssignRequest,
    TicketCancelRequest,
    TicketCloseRequest,
    TicketCreateRequest,
    TicketDetailResponse,
    TicketFilterParams,
    TicketListResponse,
    TicketPoolFilterParams,
    TicketPriorityUpdateRequest,
    TicketRejectRequest,
    TicketReopenRequest,
    TicketResolveRequest,
    TicketSoftDeleteRequest,
    TicketStatusHistoryItemResponse,
    TicketStatusHistoryListResponse,
    TicketSummaryResponse,
    TicketTransferRequest,
    TicketUpdateRequest,
)
from app.api.schemas.users import PaginationResponse
from app.core.errors import ErrorResponse
from app.domain.idempotency import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENCY_REPLAYED_HEADER,
)
from app.models import User
from app.repositories.tickets import TicketListFilters
from app.services.statistics import invalidate_statistics_cache
from app.services.ticket_workflow import (
    assign_ticket,
    claim_ticket,
    close_ticket,
    list_pool_tickets,
    list_ticket_history,
    reopen_ticket,
    resolve_ticket,
    start_ticket,
    transfer_ticket,
)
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
    summary="创建工单（支持 Idempotency-Key 幂等）",
    description=(
        "必须提供 `Idempotency-Key` 请求头（16–128 位字母、数字或 `._-:`）。"
        "同用户同键同请求体返回原工单并附加 `Idempotency-Replayed: true`；"
        "同用户同键不同请求体返回 `409 BUSINESS_CONFLICT`。"
    ),
    responses={
        400: {"model": ErrorResponse, "description": "缺失或非法的 Idempotency-Key 请求头"},
        409: {"model": ErrorResponse, "description": "幂等键已被用于不同的请求内容"},
        422: {"model": ErrorResponse, "description": "标题、描述或枚举参数校验失败"},
        429: {"model": ErrorResponse, "description": "建单频率超过限制，响应头包含 Retry-After"},
    },
)
async def create_ticket_endpoint(
    body: TicketCreateRequest,
    request: Request,
    response: Response,
    actor: Annotated[User, Depends(get_employee_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    idempotency_key: Annotated[
        str | None,
        Header(
            alias=IDEMPOTENCY_KEY_HEADER,
            description="客户端生成的唯一幂等键（16–128 字符，推荐 UUID）",
        ),
    ] = None,
) -> TicketDetailResponse:
    """由当前登录员工幂等提交新工单，初始状态固定为待受理（`pending_acceptance`）。"""
    await enforce_ticket_create_rate_limit(request, user_id=actor.id)
    settings = request.app.state.settings
    result = await create_ticket(
        session,
        actor,
        title=body.title,
        description=body.description,
        ticket_type=body.ticket_type,
        priority=body.priority,
        idempotency_key=idempotency_key,
        idempotency_ttl_hours=settings.idempotency_ttl_hours,
        request_id=_request_id(request),
    )
    if result.replayed:
        response.headers[IDEMPOTENCY_REPLAYED_HEADER] = "true"
    else:
        await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(result.ticket)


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


_POOL_VIEWER = require_roles("technician", "admin")


@router.get(
    "/pool",
    response_model=TicketListResponse,
    status_code=status.HTTP_200_OK,
    summary="查询待分配工单池",
    responses={
        422: {"model": ErrorResponse, "description": "分页、枚举或时间筛选参数校验失败"},
    },
)
async def list_ticket_pool_endpoint(
    query: Annotated[TicketPoolFilterParams, Query()],
    actor: Annotated[User, Depends(_POOL_VIEWER)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketListResponse:
    """分页返回处于 `pending_acceptance` 且无处理人的待领取工单（仅技术员或管理员可见）。"""
    filters = TicketListFilters(
        page=query.page,
        page_size=query.page_size,
        ticket_type=query.ticket_type.value if query.ticket_type is not None else None,
        priority=query.priority.value if query.priority is not None else None,
        created_from=query.created_from,
        created_to=query.created_to,
        updated_from=query.updated_from,
        updated_to=query.updated_to,
        keyword=query.keyword,
        sort_by=query.sort_by,
        sort_order=query.sort_order,
    )
    tickets, total = await list_pool_tickets(session, actor, filters)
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
    await invalidate_statistics_cache(get_redis_client(request))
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
    await invalidate_statistics_cache(get_redis_client(request))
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
    await invalidate_statistics_cache(get_redis_client(request))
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
    await invalidate_statistics_cache(get_redis_client(request))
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
    await invalidate_statistics_cache(get_redis_client(request))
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
        429: {"model": ErrorResponse, "description": "评论频率超过限制，响应头包含 Retry-After"},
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
    await enforce_comment_create_rate_limit(request, user_id=actor.id)
    comment = await add_ticket_comment(
        session,
        actor,
        ticket_id,
        content=body.content,
        visibility=body.visibility,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return CommentResponse.from_comment(comment)


@router.post(
    "/{ticket_id}/assign",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员分配待受理工单",
    description=(
        "合法前置状态：`pending_acceptance`（且无当前处理人）。"
        "目标必须是已启用且具备 `technician` 角色的账号；成功后进入 `assigned`。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或已软删除"},
        409: {"model": ErrorResponse, "description": "工单已分配、非待受理或目标非启用技术人员"},
        422: {"model": ErrorResponse, "description": "请求参数校验失败"},
    },
)
async def assign_ticket_endpoint(
    ticket_id: int,
    body: TicketAssignRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """管理员将待受理工单分配给指定启用技术人员。"""
    ticket = await assign_ticket(
        session,
        actor,
        ticket_id,
        assignee_id=body.assignee_id,
        reason=body.reason,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/claim",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="技术人员并发安全领取工单",
    description=(
        "合法前置状态：`pending_acceptance`（且无当前处理人）。"
        "仅限 `technician` 角色调用；MySQL 原子条件更新保证并发竞争仅一人成功进入 `assigned`。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或已软删除"},
        409: {"model": ErrorResponse, "description": "工单已被他人领取或状态不允许领取"},
    },
)
async def claim_ticket_endpoint(
    ticket_id: int,
    request: Request,
    actor: Annotated[User, Depends(get_technician_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """技术人员从待分配池主动领取工单。"""
    ticket = await claim_ticket(
        session,
        actor,
        ticket_id,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/transfer",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员转派工单处理人",
    description=(
        "合法前置状态：`assigned` 或 `in_progress`。"
        "转派保持当前状态不变，新处理人必须为启用技术人员且不能与原处理人相同。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或已软删除"},
        409: {
            "model": ErrorResponse,
            "description": "工单状态不允许转派、新旧处理人相同或目标无效",
        },
        422: {"model": ErrorResponse, "description": "请求参数校验失败"},
    },
)
async def transfer_ticket_endpoint(
    ticket_id: int,
    body: TicketTransferRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """管理员将已分配或处理中工单转派给另一位启用技术人员。"""
    ticket = await transfer_ticket(
        session,
        actor,
        ticket_id,
        new_assignee_id=body.assignee_id,
        reason=body.reason,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/start",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="当前处理人开始处理工单",
    description=(
        "合法前置状态：`assigned`。仅工单当前负责的 `technician` 可调用（管理员不可代点）；"
        "成功后进入 `in_progress`。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "工单状态不是已分配"},
    },
)
async def start_ticket_endpoint(
    ticket_id: int,
    request: Request,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """当前处理技术人员将已分配工单置为处理中。"""
    ticket = await start_ticket(
        session,
        actor,
        ticket_id,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/resolve",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="当前处理人标记工单已解决",
    description=(
        "合法前置状态：`in_progress`。仅当前负责的 `technician` 可调用并须填写解决说明；"
        "成功后进入 `pending_confirmation` 并记录解决时间。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "工单状态不是处理中"},
        422: {"model": ErrorResponse, "description": "缺少解决说明"},
    },
)
async def resolve_ticket_endpoint(
    ticket_id: int,
    body: TicketResolveRequest,
    request: Request,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """当前负责技术人员填写解决说明后将工单推进为待确认。"""
    ticket = await resolve_ticket(
        session,
        actor,
        ticket_id,
        summary=body.summary,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/close",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="提交员工确认关闭工单",
    description=(
        "合法前置状态：`pending_confirmation`。仅提交员工本人可确认关闭（管理员不可代操作）；"
        "成功后进入终态 `closed`。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "工单非待确认或已关闭"},
    },
)
async def close_ticket_endpoint(
    ticket_id: int,
    request: Request,
    actor: Annotated[User, Depends(get_employee_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    body: TicketCloseRequest | None = None,
) -> TicketDetailResponse:
    """提交员工确认处理结果并关闭工单。"""
    ticket = await close_ticket(
        session,
        actor,
        ticket_id,
        reason=body.reason if body is not None else None,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.post(
    "/{ticket_id}/reopen",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="提交员工重新打开待确认工单",
    description=(
        "合法前置状态：`pending_confirmation`。仅提交员工本人可操作且必须填写原因；"
        "成功后回到 `in_progress` 并保留原处理人与首次解决时间。"
    ),
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或不可见"},
        409: {"model": ErrorResponse, "description": "工单非待确认或已进入终态"},
        422: {"model": ErrorResponse, "description": "缺少重新打开原因"},
    },
)
async def reopen_ticket_endpoint(
    ticket_id: int,
    body: TicketReopenRequest,
    request: Request,
    actor: Annotated[User, Depends(get_employee_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> TicketDetailResponse:
    """提交员工不认可处理结果，填写原因重新打开工单。"""
    ticket = await reopen_ticket(
        session,
        actor,
        ticket_id,
        reason=body.reason,
        request_id=_request_id(request),
    )
    await invalidate_statistics_cache(get_redis_client(request))
    return TicketDetailResponse.from_ticket(ticket)


@router.get(
    "/{ticket_id}/history",
    response_model=TicketStatusHistoryListResponse,
    status_code=status.HTTP_200_OK,
    summary="按权限分页查询工单状态变更历史",
    responses={
        404: {"model": ErrorResponse, "description": "工单不存在或对当前用户不可见"},
    },
)
async def list_ticket_history_endpoint(
    ticket_id: int,
    actor: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> TicketStatusHistoryListResponse:
    """按时间正序查看可见工单的每次状态变化、操作人和原因。"""
    entries, total = await list_ticket_history(
        session,
        actor,
        ticket_id,
        page=page,
        page_size=page_size,
    )
    return TicketStatusHistoryListResponse(
        items=[TicketStatusHistoryItemResponse.from_history(item) for item in entries],
        pagination=PaginationResponse.create(page, page_size, total),
    )
