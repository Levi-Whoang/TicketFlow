"""管理员统计分析 HTTP 路由（支持 Redis 缓存与 X-Cache 响应头）。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_admin_user
from app.api.deps.database import get_async_session
from app.api.deps.redis import get_redis_client
from app.api.schemas.statistics import (
    TechnicianStatisticsFilterParams,
    TechnicianStatisticsResponse,
    TechnicianWorkloadItemResponse,
    TicketStatisticsFilterParams,
    TicketStatisticsResponse,
)
from app.core.errors import ErrorResponse
from app.infrastructure.redis_client import AsyncRedisClient
from app.models import User
from app.repositories.statistics import TechnicianStatsFilters, TicketStatsFilters
from app.services.statistics import get_technician_statistics, get_ticket_statistics

router = APIRouter(
    prefix="/statistics",
    tags=["统计分析"],
    responses={
        401: {"model": ErrorResponse, "description": "未登录或令牌失效"},
        403: {"model": ErrorResponse, "description": "仅管理员可访问统计接口"},
    },
)


@router.get(
    "/tickets",
    response_model=TicketStatisticsResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员查询工单与 SLA 统计",
    description=(
        "支持按创建时间范围、工单类型和优先级筛选；"
        "结果由 Redis 按版本号缓存并返回 `X-Cache: HIT|MISS`。"
    ),
    responses={
        422: {"model": ErrorResponse, "description": "筛选参数或时间范围校验失败"},
    },
)
async def get_ticket_statistics_endpoint(
    query: Annotated[TicketStatisticsFilterParams, Query()],
    request: Request,
    response: Response,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    redis_client: Annotated[AsyncRedisClient | None, Depends(get_redis_client)],
) -> TicketStatisticsResponse:
    """返回工单状态分布、超时量、首次响应/解决平均耗时与 SLA 达成率。"""
    settings = request.app.state.settings
    filters = TicketStatsFilters(
        created_from=query.created_from,
        created_to=query.created_to,
        ticket_type=query.ticket_type.value if query.ticket_type is not None else None,
        priority=query.priority.value if query.priority is not None else None,
    )
    data, cache_hit = await get_ticket_statistics(
        session,
        actor,
        filters,
        redis_client=redis_client,
        ttl_seconds=settings.stats_cache_ttl_seconds,
    )
    response.headers["X-Cache"] = "HIT" if cache_hit else "MISS"
    return TicketStatisticsResponse.from_data(data)


@router.get(
    "/technicians",
    response_model=TechnicianStatisticsResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员查询技术员负载统计",
    description=(
        "返回各技术人员当前已分配、处理中、待确认、超时及平均响应/解决耗时；支持 Redis 缓存。"
    ),
    responses={
        422: {"model": ErrorResponse, "description": "筛选参数或时间范围校验失败"},
    },
)
async def get_technician_statistics_endpoint(
    query: Annotated[TechnicianStatisticsFilterParams, Query()],
    request: Request,
    response: Response,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    redis_client: Annotated[AsyncRedisClient | None, Depends(get_redis_client)],
) -> TechnicianStatisticsResponse:
    """按技术人员汇总负载与处理效率，按在手活跃工单数倒序返回。"""
    settings = request.app.state.settings
    filters = TechnicianStatsFilters(
        created_from=query.created_from,
        created_to=query.created_to,
        ticket_type=query.ticket_type.value if query.ticket_type is not None else None,
        priority=query.priority.value if query.priority is not None else None,
        include_inactive=query.include_inactive,
    )
    items, cache_hit = await get_technician_statistics(
        session,
        actor,
        filters,
        redis_client=redis_client,
        ttl_seconds=settings.stats_cache_ttl_seconds,
    )
    response.headers["X-Cache"] = "HIT" if cache_hit else "MISS"
    return TechnicianStatisticsResponse(
        items=[TechnicianWorkloadItemResponse.from_data(item) for item in items],
    )
