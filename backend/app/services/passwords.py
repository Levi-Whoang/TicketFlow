"""首次改密业务用例。"""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessConflictError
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
