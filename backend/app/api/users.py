"""管理员账号管理接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_admin_user
from app.api.deps.database import get_async_session
from app.api.schemas.users import (
    PaginationResponse,
    PasswordResetRequest,
    UserCreateRequest,
    UserListResponse,
    UserResponse,
    UserRoleUpdateRequest,
    UserStatusUpdateRequest,
)
from app.core.errors import ErrorResponse
from app.services.passwords import reset_user_password
from app.services.users import (
    create_user,
    get_user,
    list_users,
    set_user_active,
    set_user_roles,
)

router = APIRouter(
    prefix="/api/v1/users",
    tags=["账号管理"],
    dependencies=[Depends(get_admin_user)],
    responses={
        401: {
            "model": ErrorResponse,
            "description": "未登录、令牌无效或令牌已失效",
        },
        403: {
            "model": ErrorResponse,
            "description": "非管理员或首次改密令牌禁止访问",
        },
    },
)


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建员工或技术人员账号",
)
async def create_user_endpoint(
    body: UserCreateRequest,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> UserResponse:
    """创建账号并返回不含密码字段的资料。"""
    user = await create_user(
        session,
        username=body.username,
        email=str(body.email),
        initial_password=body.initial_password.get_secret_value(),
        role_code=body.role_code,
    )
    return UserResponse.from_user(user)


@router.get(
    "",
    response_model=UserListResponse,
    summary="分页查询账号",
)
async def list_users_endpoint(
    session: Annotated[AsyncSession, Depends(get_async_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> UserListResponse:
    """按固定排序分页返回账号资料。"""
    users, total = await list_users(session, page=page, page_size=page_size)
    return UserListResponse(
        items=[UserResponse.from_user(user) for user in users],
        pagination=PaginationResponse.create(page, page_size, total),
    )


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    summary="查询账号详情",
)
async def get_user_endpoint(
    user_id: int,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> UserResponse:
    """返回单个账号的安全字段和角色。"""
    user = await get_user(session, user_id)
    return UserResponse.from_user(user)


@router.patch(
    "/{user_id}/status",
    response_model=UserResponse,
    summary="启用或停用账号",
)
async def set_user_status_endpoint(
    user_id: int,
    body: UserStatusUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> UserResponse:
    """更新账号启用状态；停用会使所有现有令牌失效。"""
    user = await set_user_active(session, user_id, is_active=body.is_active)
    return UserResponse.from_user(user)


@router.put(
    "/{user_id}/roles",
    response_model=UserResponse,
    summary="设置账号角色",
)
async def set_user_roles_endpoint(
    user_id: int,
    body: UserRoleUpdateRequest,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> UserResponse:
    """按请求设置角色，并始终保留员工基础角色。"""
    user = await set_user_roles(session, user_id, role_codes=list(body.roles))
    return UserResponse.from_user(user)


@router.post(
    "/{user_id}/password-reset",
    status_code=status.HTTP_200_OK,
    summary="管理员重置用户密码",
    responses={404: {"model": ErrorResponse, "description": "账号不存在"}},
)
async def reset_user_password_endpoint(
    user_id: int,
    body: PasswordResetRequest,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> dict[str, bool]:
    """设置临时密码并强制用户首次改密。"""
    user = await get_user(session, user_id)
    await reset_user_password(
        session,
        user,
        body.temporary_password.get_secret_value(),
    )
    return {"must_change_password": True, "relogin_required": True}
