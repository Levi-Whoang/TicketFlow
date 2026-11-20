"""管理员账号管理业务用例。"""

import asyncio

from sqlalchemy import delete, select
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


async def set_user_active(
    session: AsyncSession,
    user_id: int,
    *,
    is_active: bool,
) -> User:
    """启用或停用账号；停用时递增令牌版本以撤销现有令牌。"""
    repository = UserRepository(session)
    user = await repository.get_user(user_id)
    if user is None:
        raise ResourceNotFoundError("账号不存在")

    if user.is_active and not is_active:
        user.token_version += 1
    user.is_active = is_active
    await session.commit()

    updated_user = await repository.get_user(user_id)
    if updated_user is None:
        raise RuntimeError("账号状态提交后未能重新读取")
    return updated_user


async def set_user_roles(
    session: AsyncSession,
    user_id: int,
    *,
    role_codes: list[str],
) -> User:
    """替换用户角色集合，并始终保留员工基础角色。"""
    repository = UserRepository(session)
    user = await repository.get_user(user_id)
    if user is None:
        raise ResourceNotFoundError("账号不存在")
    if any(code not in BUILTIN_ROLE_DETAILS for code in role_codes):
        raise ValueError("角色代码无效")

    role_codes = sorted(set(role_codes) | {"employee"})
    result = await session.scalars(select(Role).where(Role.code.in_(role_codes)))
    roles = {role.code: role for role in result.all()}
    if set(roles) != set(role_codes):
        raise RuntimeError("RBAC 内置角色尚未初始化")
    await session.execute(delete(UserRole).where(UserRole.user_id == user_id))
    session.add_all(UserRole(user_id=user_id, role_id=roles[code].id) for code in role_codes)
    await session.commit()
    session.expire(user, ["user_roles"])
    updated_user = await repository.get_user(user_id)
    if updated_user is None:
        raise RuntimeError("角色更新后未能重新读取账号")
    return updated_user
