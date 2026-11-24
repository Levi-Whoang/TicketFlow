"""登录认证与 JWT 签发业务用例。"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.errors import AuthenticationError
from app.core.security.passwords import hash_password, verify_password
from app.core.security.tokens import (
    API_SCOPE,
    PASSWORD_CHANGE_SCOPE,
    create_access_token,
)
from app.repositories.users import UserRepository

_DUMMY_PASSWORD_HASH = hash_password("dummy-password-for-timing-balance")


@dataclass(frozen=True, slots=True)
class LoginResult:
    """登录成功后的短期令牌信息。"""

    access_token: str
    token_type: str
    expires_in: int
    must_change_password: bool


async def login_user(
    session: AsyncSession,
    settings: Settings,
    *,
    identifier: str,
    password: str,
) -> LoginResult:
    """校验用户名或邮箱与密码，成功后更新登录时间并签发短期 JWT。"""
    user = await UserRepository(session).get_by_identifier(identifier)
    password_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    password_valid = await asyncio.to_thread(verify_password, password, password_hash)
    if user is None or not password_valid or not user.is_active:
        raise AuthenticationError()

    user.last_login_at = datetime.now(UTC).replace(tzinfo=None)
    await session.commit()

    scope = PASSWORD_CHANGE_SCOPE if user.must_change_password else API_SCOPE
    access_token = create_access_token(
        user.id,
        user.token_version,
        settings,
        scope=scope,
    )
    return LoginResult(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        must_change_password=user.must_change_password,
    )
