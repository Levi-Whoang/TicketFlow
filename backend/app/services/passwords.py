"""首次改密业务用例。"""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AuthenticationError, BusinessConflictError
from app.core.security.passwords import hash_password, verify_password
from app.models import User


async def change_initial_password(
    session: AsyncSession,
    user: User,
    new_password: str,
) -> None:
    """保存首次改密结果并撤销旧令牌。"""
    if not user.must_change_password:
        raise BusinessConflictError("账号不需要首次改密")
    if await asyncio.to_thread(verify_password, new_password, user.password_hash):
        raise BusinessConflictError("新密码不能与初始密码相同")

    user.password_hash = await asyncio.to_thread(hash_password, new_password)
    user.must_change_password = False
    user.token_version += 1
    await session.commit()


async def change_user_password(
    session: AsyncSession,
    user: User,
    old_password: str,
    new_password: str,
) -> None:
    """校验旧密码后修改密码并撤销现有令牌。"""
    if not await asyncio.to_thread(verify_password, old_password, user.password_hash):
        raise AuthenticationError("旧密码不正确")
    if await asyncio.to_thread(verify_password, new_password, user.password_hash):
        raise BusinessConflictError("新密码不能与旧密码相同")
    user.password_hash = await asyncio.to_thread(hash_password, new_password)
    user.must_change_password = False
    user.token_version += 1
    await session.commit()


async def reset_user_password(
    session: AsyncSession,
    user: User,
    temporary_password: str,
) -> None:
    """设置管理员提供的临时密码并要求用户首次改密。"""
    user.password_hash = await asyncio.to_thread(hash_password, temporary_password)
    user.must_change_password = True
    user.token_version += 1
    await session.commit()
