"""管理员账号管理业务用例。"""

import asyncio

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessConflictError, ResourceNotFoundError
from app.core.security.passwords import hash_password
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole
from app.repositories.users import UserRepository


async def create_user(
    session: AsyncSession,
    *,
    username: str,
    email: str,
    initial_password: str,
    role_code: str,
) -> User:
    """创建员工或技术人员账号，并设置首次改密状态。"""
    if role_code not in BUILTIN_ROLE_DETAILS or role_code == "admin":
        raise ValueError("只能通过此用例创建员工或技术人员账号")

    role_codes = ["employee"]
    if role_code == "technician":
        role_codes.append("technician")
    role_result = await session.scalars(select(Role).where(Role.code.in_(role_codes)))
    roles_by_code = {role.code: role for role in role_result.all()}
    if set(roles_by_code) != set(role_codes):
        raise RuntimeError("RBAC 内置角色尚未初始化")

    user = User(
        username=username,
        email=email,
        password_hash=await asyncio.to_thread(hash_password, initial_password),
        must_change_password=True,
        user_roles=[UserRole(role=roles_by_code[code]) for code in role_codes],
    )
    session.add(user)
    try:
        await session.flush()
        user_id = user.id
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise BusinessConflictError("用户名或邮箱已存在") from None

    created_user = await UserRepository(session).get_user(user_id)
    if created_user is None:
        raise RuntimeError("账号提交后未能重新读取")
    return created_user


async def list_users(
    session: AsyncSession,
    *,
    page: int,
    page_size: int,
) -> tuple[list[User], int]:
    """分页查询所有账号及角色。"""
    return await UserRepository(session).list_users(page, page_size)


async def get_user(session: AsyncSession, user_id: int) -> User:
    """查询账号详情；找不到时返回统一资源不存在错误。"""
    user = await UserRepository(session).get_user(user_id)
    if user is None:
        raise ResourceNotFoundError("账号不存在")
    return user
