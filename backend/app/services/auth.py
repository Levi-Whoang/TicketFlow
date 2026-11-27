"""登录认证与 JWT 签发业务用例。"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.errors import AuthenticationError
from app.core.security.passwords import hash_password, verify_password
from app.core.security.tokens import (
    API_SCOPE,
    PASSWORD_CHANGE_SCOPE,
    create_access_token,
)
from app.models import User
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
    """校验用户名或邮箱与密码，成功后原子核验激活态与版本号并签发短期 JWT。"""
    user = await UserRepository(session).get_by_identifier(identifier)
    password_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    expected_version = user.token_version if user is not None else -1
    expected_must_change = user.must_change_password if user is not None else False
    user_id = user.id if user is not None else -1

    password_valid = await asyncio.to_thread(verify_password, password, password_hash)
    if user is None or not password_valid or not user.is_active:
        raise AuthenticationError()

    login_time = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    result = await session.execute(
        update(User)
        .where(
            User.id == user_id,
            User.is_active.is_(True),
            User.token_version == expected_version,
            User.password_hash == password_hash,
        )
        .values(last_login_at=login_time)
        .execution_options(synchronize_session=False),
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        await session.rollback()
        raise AuthenticationError()
    await session.commit()
    session.expire(user)

    scope = PASSWORD_CHANGE_SCOPE if expected_must_change else API_SCOPE
    access_token = create_access_token(
        user_id,
        expected_version,
        settings,
        scope=scope,
    )
    return LoginResult(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        must_change_password=expected_must_change,
    )
