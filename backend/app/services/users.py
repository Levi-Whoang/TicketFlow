"""管理员账号管理业务用例。"""

import asyncio

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessConflictError, ResourceNotFoundError
from app.core.security.passwords import hash_password
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole
from app.repositories.users import UserRepository
from app.services.audit import AuditAction, append_audit_log


async def create_user(
    session: AsyncSession,
    *,
    username: str,
    email: str,
    initial_password: str,
    role_code: str,
    actor_id: int | None = None,
    request_id: str | None = None,
) -> User:
    """创建员工或技术人员账号，并设置首次改密状态与审计记录。"""
    if role_code not in BUILTIN_ROLE_DETAILS or role_code == "admin":
        raise ValueError("只能通过此用例创建员工或技术人员账号")

    role_codes = ["employee"]
    if role_code == "technician":
        role_codes.append("technician")
    role_result = await session.scalars(select(Role).where(Role.code.in_(role_codes)))
    roles_by_code = {role.code: role for role in role_result.all()}
    if set(roles_by_code) != set(role_codes):
        raise RuntimeError("RBAC 内置角色尚未初始化")

    password_hash = await asyncio.to_thread(hash_password, initial_password)
    user = User(
        username=username,
        email=email,
        password_hash=password_hash,
        must_change_password=True,
        user_roles=[UserRole(role=roles_by_code[code]) for code in role_codes],
    )
    session.add(user)
    try:
        await session.flush()
        user_id = user.id
        append_audit_log(
            session,
            actor_id=actor_id,
            ticket_id=None,
            action=AuditAction.USER_CREATED,
            entity_type="user",
            entity_id=user_id,
            before_data=None,
            after_data={
                "username": username,
                "email": email,
                "roles": sorted(role_codes),
                "is_active": True,
                "must_change_password": True,
            },
            request_id=request_id,
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise BusinessConflictError("用户名或邮箱已存在") from None
    except Exception:
        await session.rollback()
        raise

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
    actor: User | None = None,
    request_id: str | None = None,
) -> User:
    """启用或停用账号；禁止自停用与移除末位活跃管理员，停用时原子递增令牌版本。"""
    if actor is not None and actor.id == user_id and not is_active:
        raise BusinessConflictError("不能停用当前登录的管理员账号")

    repository = UserRepository(session)
    try:
        active_admin_ids = await repository.lock_active_admin_ids() if not is_active else []
        user = await repository.get_user_for_update(user_id)
        if user is None:
            await session.rollback()
            raise ResourceNotFoundError("账号不存在")

        current_roles = sorted({link.role.code for link in user.user_roles})
        if (
            not is_active
            and user.is_active
            and "admin" in current_roles
            and len(active_admin_ids) <= 1
        ):
            await session.rollback()
            raise BusinessConflictError("系统至少需要保留一个启用状态的管理员账号")

        previous_active = user.is_active
        values: dict[str, object] = {"is_active": is_active}
        if previous_active and not is_active:
            values["token_version"] = User.token_version + 1

        await session.execute(
            update(User)
            .where(User.id == user_id)
            .values(**values)
            .execution_options(synchronize_session=False),
        )
        append_audit_log(
            session,
            actor_id=actor.id if actor is not None else None,
            ticket_id=None,
            action=AuditAction.USER_STATUS_CHANGED,
            entity_type="user",
            entity_id=user_id,
            before_data={"is_active": previous_active},
            after_data={"is_active": is_active},
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    session.expire(user)
    updated_user = await repository.get_user(user_id)
    if updated_user is None:
        raise RuntimeError("账号状态提交后未能重新读取")
    return updated_user


async def set_user_roles(
    session: AsyncSession,
    user_id: int,
    *,
    role_codes: list[str],
    actor: User | None = None,
    request_id: str | None = None,
) -> User:
    """在行锁保护下按差集替换用户角色集合，防止自降权、移除末位管理员与并发死锁。"""
    if any(code not in BUILTIN_ROLE_DETAILS for code in role_codes):
        raise ValueError("角色代码无效")

    normalized_role_codes = sorted(set(role_codes) | {"employee"})
    if actor is not None and actor.id == user_id and "admin" not in normalized_role_codes:
        raise BusinessConflictError("不能撤销当前登录管理员自身的管理员角色")

    repository = UserRepository(session)
    try:
        active_admin_ids = (
            await repository.lock_active_admin_ids() if "admin" not in normalized_role_codes else []
        )
        user = await repository.get_user_for_update(user_id)
        if user is None:
            await session.rollback()
            raise ResourceNotFoundError("账号不存在")

        current_role_codes = sorted({link.role.code for link in user.user_roles})
        if (
            "admin" in current_role_codes
            and "admin" not in normalized_role_codes
            and user.is_active
            and len(active_admin_ids) <= 1
        ):
            await session.rollback()
            raise BusinessConflictError("系统至少需要保留一个启用状态的管理员账号")

        result = await session.scalars(select(Role).where(Role.code.in_(normalized_role_codes)))
        roles = {role.code: role for role in result.all()}
        if set(roles) != set(normalized_role_codes):
            await session.rollback()
            raise RuntimeError("RBAC 内置角色尚未初始化")

        current_role_ids = {link.role_id for link in user.user_roles}
        target_role_ids = {roles[code].id for code in normalized_role_codes}
        to_remove = current_role_ids - target_role_ids
        to_add = target_role_ids - current_role_ids

        if to_remove:
            await session.execute(
                delete(UserRole).where(
                    UserRole.user_id == user_id,
                    UserRole.role_id.in_(to_remove),
                ),
            )
        if to_add:
            session.add_all(UserRole(user_id=user_id, role_id=role_id) for role_id in to_add)

        append_audit_log(
            session,
            actor_id=actor.id if actor is not None else None,
            ticket_id=None,
            action=AuditAction.USER_ROLES_UPDATED,
            entity_type="user",
            entity_id=user_id,
            before_data={"roles": current_role_codes},
            after_data={"roles": normalized_role_codes},
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    session.expire(user, ["user_roles"])
    updated_user = await repository.get_user(user_id)
    if updated_user is None:
        raise RuntimeError("角色更新后未能重新读取账号")
    return updated_user
