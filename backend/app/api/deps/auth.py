"""认证与首次改密依赖。"""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.core.errors import AuthenticationError
from app.core.security.scopes import enforce_user_scope
from app.core.security.tokens import (
    PASSWORD_CHANGE_SCOPE,
    decode_password_change_token,
)
from app.models import User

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
