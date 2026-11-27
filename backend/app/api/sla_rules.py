"""管理员 SLA 规则管理接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_admin_user
from app.api.deps.database import get_async_session
from app.api.schemas.sla import (
    SlaRuleCreateRequest,
    SlaRuleListResponse,
    SlaRuleResponse,
    SlaRuleUpdateRequest,
)
from app.api.schemas.users import PaginationResponse
from app.core.errors import ErrorResponse
from app.models import User
from app.services.sla import create_sla_rule, list_sla_rules, update_sla_rule

router = APIRouter(
    prefix="/sla-rules",
    tags=["SLA 规则"],
    dependencies=[Depends(get_admin_user)],
    responses={
        401: {"model": ErrorResponse, "description": "未登录、令牌无效或已失效"},
        403: {"model": ErrorResponse, "description": "仅管理员可管理 SLA 规则"},
    },
)


@router.get(
    "",
    response_model=SlaRuleListResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员分页查询 SLA 规则",
)
async def list_sla_rules_endpoint(
    session: Annotated[AsyncSession, Depends(get_async_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SlaRuleListResponse:
    rules, total = await list_sla_rules(session, page=page, page_size=page_size)
    return SlaRuleListResponse(
        items=[SlaRuleResponse.from_rule(item) for item in rules],
        pagination=PaginationResponse.create(page, page_size, total),
    )


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


@router.post(
    "",
    response_model=SlaRuleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="管理员创建 SLA 规则",
    responses={
        409: {"model": ErrorResponse, "description": "相同类型与优先级的 SLA 规则已存在"},
        422: {"model": ErrorResponse, "description": "时限非正整数或预警时间配置非法"},
    },
)
async def create_sla_rule_endpoint(
    body: SlaRuleCreateRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> SlaRuleResponse:
    rule = await create_sla_rule(
        session,
        ticket_type=body.ticket_type,
        priority=body.priority,
        response_minutes=body.response_minutes,
        resolution_minutes=body.resolution_minutes,
        warning_before_minutes=body.warning_before_minutes,
        is_enabled=body.is_enabled,
        actor=actor,
        request_id=_request_id(request),
    )
    return SlaRuleResponse.from_rule(rule)


@router.patch(
    "/{rule_id}",
    response_model=SlaRuleResponse,
    status_code=status.HTTP_200_OK,
    summary="管理员修改 SLA 规则",
    responses={
        404: {"model": ErrorResponse, "description": "SLA 规则不存在"},
        422: {"model": ErrorResponse, "description": "时限参数校验失败"},
    },
)
async def update_sla_rule_endpoint(
    rule_id: int,
    body: SlaRuleUpdateRequest,
    request: Request,
    actor: Annotated[User, Depends(get_admin_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> SlaRuleResponse:
    """修改规则模板，仅影响后续新建工单，不回溯修改已有工单快照。"""
    rule = await update_sla_rule(
        session,
        rule_id,
        response_minutes=body.response_minutes,
        resolution_minutes=body.resolution_minutes,
        warning_before_minutes=body.warning_before_minutes,
        is_enabled=body.is_enabled,
        actor=actor,
        request_id=_request_id(request),
    )
    return SlaRuleResponse.from_rule(rule)
