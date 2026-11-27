"""认证接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import (
    get_api_user,
    get_current_user,
    get_initial_password_change_user,
)
from app.api.deps.database import get_async_session
from app.api.deps.redis import (
    enforce_login_identifier_rate_limit,
    enforce_login_rate_limit,
    enforce_password_change_rate_limit,
)
from app.api.schemas.auth import (
    InitialPasswordChangeRequest,
    InitialPasswordChangeResponse,
    LoginRequest,
    LoginResponse,
    PasswordChangeRequest,
)
from app.api.schemas.users import UserResponse
from app.core.errors import ErrorResponse
from app.models import User
from app.services.auth import login_user
from app.services.passwords import change_initial_password, change_user_password

router = APIRouter(prefix="/auth", tags=["认证"])

_AUTH_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {
        "model": ErrorResponse,
        "description": "未登录、令牌无效、过期、账号停用或令牌版本不匹配",
    },
    403: {
        "model": ErrorResponse,
        "description": "令牌作用域或账号角色不允许访问当前接口",
    },
}


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="用户名或邮箱登录",
    dependencies=[Depends(enforce_login_rate_limit)],
    responses={
        401: {
            "model": ErrorResponse,
            "description": "用户名/邮箱不存在、密码错误或账号已停用",
        },
        422: {
            "model": ErrorResponse,
            "description": "请求参数校验失败",
        },
        429: {
            "model": ErrorResponse,
            "description": "登录请求频率超过限制，响应头包含 Retry-After",
        },
    },
)
async def login(
    body: LoginRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> LoginResponse:
    """验证账号凭据并签发短期 JWT 访问令牌。"""
    await enforce_login_identifier_rate_limit(request, identifier=body.identifier)
    result = await login_user(
        session,
        request.app.state.settings,
        identifier=body.identifier,
        password=body.password.get_secret_value(),
    )
    return LoginResponse(
        access_token=result.access_token,
        expires_in=result.expires_in,
        must_change_password=result.must_change_password,
    )


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="获取当前登录用户信息",
    responses=_AUTH_ERROR_RESPONSES,
)
async def get_me(
    user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    """返回当前登录账号的安全字段及数据库最新角色列表。"""
    return UserResponse.from_user(user)


@router.post(
    "/change-password",
    response_model=InitialPasswordChangeResponse,
    status_code=status.HTTP_200_OK,
    summary="首次修改密码",
    responses={
        **_AUTH_ERROR_RESPONSES,
        409: {
            "model": ErrorResponse,
            "description": "账号不需要首次改密或新密码与初始密码相同",
        },
        429: {
            "model": ErrorResponse,
            "description": "改密请求过于频繁，响应头包含 Retry-After",
        },
    },
)
async def change_password(
    body: InitialPasswordChangeRequest,
    request: Request,
    user: Annotated[User, Depends(get_initial_password_change_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> InitialPasswordChangeResponse:
    """更新首次密码并要求用户重新登录。"""
    await enforce_password_change_rate_limit(request, user_id=user.id)
    await change_initial_password(
        session,
        user,
        body.new_password.get_secret_value(),
    )
    return InitialPasswordChangeResponse()


@router.post(
    "/password",
    response_model=InitialPasswordChangeResponse,
    status_code=status.HTTP_200_OK,
    summary="已登录用户修改密码",
    responses={
        **_AUTH_ERROR_RESPONSES,
        409: {
            "model": ErrorResponse,
            "description": "新密码不能与旧密码相同",
        },
        429: {
            "model": ErrorResponse,
            "description": "改密请求过于频繁，响应头包含 Retry-After",
        },
    },
)
async def change_user_password_endpoint(
    body: PasswordChangeRequest,
    request: Request,
    user: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> InitialPasswordChangeResponse:
    """验证旧密码后修改密码，并要求重新登录。"""
    await enforce_password_change_rate_limit(request, user_id=user.id)
    await change_user_password(
        session,
        user,
        body.old_password.get_secret_value(),
        body.new_password.get_secret_value(),
    )
    return InitialPasswordChangeResponse()
