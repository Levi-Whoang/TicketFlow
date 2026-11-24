"""认证、令牌版本校验、作用域限制与角色并集权限依赖。"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.core.errors import AuthenticationError, AuthorizationError
from app.core.security.scopes import enforce_user_scope
from app.core.security.tokens import (
    API_SCOPE,
    PASSWORD_CHANGE_SCOPE,
    AccessTokenClaims,
    decode_access_token,
)
from app.models import BUILTIN_ROLE_DETAILS, User
from app.repositories.users import UserRepository

_BEARER = HTTPBearer(auto_error=False)


def get_user_role_codes(user: User) -> set[str]:
    """提取用户当前在数据库中生效的角色代码集合。"""
    return {user_role.role.code for user_role in user.user_roles}


async def _load_authenticated_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    session: AsyncSession,
) -> tuple[User, AccessTokenClaims]:
    """校验 Bearer JWT 并从数据库加载启用且令牌版本匹配的当前用户。"""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError()

    settings = request.app.state.settings
    claims = decode_access_token(credentials.credentials, settings)
    user = await UserRepository(session).get_user(claims.user_id)
    if user is None or not user.is_active or user.token_version != claims.token_version:
        raise AuthenticationError()
    return user, claims


async def get_initial_password_change_user(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(_BEARER),
    ],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> User:
    """校验首次改密令牌并加载当前用户。"""
    user, claims = await _load_authenticated_user(request, credentials, session)
    enforce_user_scope(
        must_change_password=user.must_change_password,
        token_scope=claims.scope,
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
    user, claims = await _load_authenticated_user(request, credentials, session)
    enforce_user_scope(
        must_change_password=user.must_change_password,
        token_scope=claims.scope,
        endpoint_scope=API_SCOPE,
    )
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], Awaitable[User]]:
    """生成基于数据库多角色并集的访问权限依赖。"""
    if not allowed_roles:
        raise ValueError("至少需要指定一个允许的角色")
    invalid = set(allowed_roles) - set(BUILTIN_ROLE_DETAILS)
    if invalid:
        raise ValueError(f"包含未知角色代码: {', '.join(sorted(invalid))}")
    required = frozenset(allowed_roles)

    async def dependency(
        user: Annotated[User, Depends(get_api_user)],
    ) -> User:
        if not (get_user_role_codes(user) & required):
            raise AuthorizationError()
        return user

    return dependency


get_current_user = get_api_user
get_employee_user = require_roles("employee")
get_technician_user = require_roles("technician")
get_admin_user = require_roles("admin")
