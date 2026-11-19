"""认证与首次改密依赖。"""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps.database import get_async_session
from app.core.errors import AuthenticationError, AuthorizationError
from app.core.security.scopes import enforce_user_scope
from app.core.security.tokens import (
    API_SCOPE,
    PASSWORD_CHANGE_SCOPE,
    decode_access_token,
    decode_password_change_token,
)
from app.models import User, UserRole

_BEARER = HTTPBearer(auto_error=False)


async def get_initial_password_change_user(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(_BEARER),
    ],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> User:
    """校验首次改密令牌并加载当前用户。"""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError()

    settings = request.app.state.settings
    claims = decode_password_change_token(credentials.credentials, settings)
    user = await session.get(User, claims.user_id)
    if (
        user is None
        or not user.is_active
        or not user.must_change_password
        or user.token_version != claims.token_version
    ):
        raise AuthenticationError()

    enforce_user_scope(
        must_change_password=user.must_change_password,
        token_scope=PASSWORD_CHANGE_SCOPE,
        endpoint_scope=PASSWORD_CHANGE_SCOPE,
    )
    return user


async def get_api_user(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(_BEARER),
    ],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> User:
    """校验常规 API 令牌并加载启用用户和当前角色。"""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError()

    settings = request.app.state.settings
    claims = decode_access_token(credentials.credentials, settings)
    if claims.scope != API_SCOPE:
        raise AuthenticationError()

    result = await session.execute(
        select(User)
        .options(selectinload(User.user_roles).selectinload(UserRole.role))
        .where(User.id == claims.user_id),
    )
    user = result.scalar_one_or_none()
    if user is None or not user.is_active or user.token_version != claims.token_version:
        raise AuthenticationError()

    enforce_user_scope(
        must_change_password=user.must_change_password,
        token_scope=claims.scope,
        endpoint_scope=API_SCOPE,
    )
    return user


async def get_admin_user(
    user: Annotated[User, Depends(get_api_user)],
) -> User:
    """只允许当前启用的管理员访问账号管理接口。"""
    if not any(user_role.role.code == "admin" for user_role in user.user_roles):
        raise AuthorizationError()
    return user
