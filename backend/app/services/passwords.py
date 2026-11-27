"""首次改密、已登录自助改密与管理员重置密码业务用例。"""

import asyncio

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ApiError,
    AuthenticationError,
    BusinessConflictError,
    ErrorCode,
    ResourceNotFoundError,
)
from app.core.security.passwords import hash_password, verify_password
from app.models import User
from app.repositories.users import UserRepository
from app.services.audit import AuditAction, append_audit_log


def _ensure_non_blank_password(password: str) -> None:
    if not password.strip():
        raise ApiError("密码不能全为空白字符", code=ErrorCode.VALIDATION_ERROR, status_code=422)


async def change_initial_password(
    session: AsyncSession,
    user: User,
    new_password: str,
) -> None:
    """原子保存首次改密结果并递增令牌版本撤销旧令牌，防止跨 Argon2id 竞态覆盖。"""
    _ensure_non_blank_password(new_password)
    if not user.must_change_password:
        raise BusinessConflictError("账号不需要首次改密")

    user_id = user.id
    expected_version = user.token_version
    expected_hash = user.password_hash

    if await asyncio.to_thread(verify_password, new_password, expected_hash):
        raise BusinessConflictError("新密码不能与初始密码相同")

    new_hash = await asyncio.to_thread(hash_password, new_password)
    result = await session.execute(
        update(User)
        .where(
            User.id == user_id,
            User.is_active.is_(True),
            User.must_change_password.is_(True),
            User.token_version == expected_version,
            User.password_hash == expected_hash,
        )
        .values(
            password_hash=new_hash,
            must_change_password=False,
            token_version=User.token_version + 1,
        )
        .execution_options(synchronize_session=False),
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        await session.rollback()
        raise BusinessConflictError("账号状态或密码已变更，请重新登录后重试")
    await session.commit()
    session.expire(user)


async def change_user_password(
    session: AsyncSession,
    user: User,
    old_password: str,
    new_password: str,
) -> None:
    """校验旧密码后原子更新密码并递增令牌版本，防止并发提交与管理员重置被覆盖。"""
    _ensure_non_blank_password(new_password)
    user_id = user.id
    expected_version = user.token_version
    expected_hash = user.password_hash

    if not await asyncio.to_thread(verify_password, old_password, expected_hash):
        raise AuthenticationError("旧密码不正确")
    if await asyncio.to_thread(verify_password, new_password, expected_hash):
        raise BusinessConflictError("新密码不能与旧密码相同")

    new_hash = await asyncio.to_thread(hash_password, new_password)
    result = await session.execute(
        update(User)
        .where(
            User.id == user_id,
            User.is_active.is_(True),
            User.token_version == expected_version,
            User.password_hash == expected_hash,
        )
        .values(
            password_hash=new_hash,
            must_change_password=False,
            token_version=User.token_version + 1,
        )
        .execution_options(synchronize_session=False),
    )
    if int(getattr(result, "rowcount", 0) or 0) != 1:
        await session.rollback()
        raise BusinessConflictError("账号状态或密码已变更，请重新登录后重试")
    await session.commit()
    session.expire(user)


async def reset_user_password(
    session: AsyncSession,
    user: User,
    temporary_password: str,
    *,
    actor_id: int | None = None,
    request_id: str | None = None,
) -> None:
    """设置管理员提供的临时密码、原子递增令牌版本并写入脱敏审计日志。"""
    _ensure_non_blank_password(temporary_password)
    user_id = user.id
    new_hash = await asyncio.to_thread(hash_password, temporary_password)
    try:
        locked = await UserRepository(session).get_user_for_update(user_id)
        if locked is None:
            await session.rollback()
            raise ResourceNotFoundError("账号不存在")

        await session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                password_hash=new_hash,
                must_change_password=True,
                token_version=User.token_version + 1,
            )
            .execution_options(synchronize_session=False),
        )
        append_audit_log(
            session,
            actor_id=actor_id,
            ticket_id=None,
            action=AuditAction.USER_PASSWORD_RESET,
            entity_type="user",
            entity_id=user_id,
            before_data={"must_change_password": locked.must_change_password},
            after_data={"must_change_password": True, "relogin_required": True},
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    session.expire(user)


async def reset_user_password_by_id(
    session: AsyncSession,
    user_id: int,
    temporary_password: str,
    *,
    actor: User,
    request_id: str | None = None,
) -> None:
    """按用户 ID 校验存在性并执行管理员密码重置（含脱敏审计留痕）。"""
    _ensure_non_blank_password(temporary_password)
    new_hash = await asyncio.to_thread(hash_password, temporary_password)
    try:
        locked = await UserRepository(session).get_user_for_update(user_id)
        if locked is None:
            await session.rollback()
            raise ResourceNotFoundError("账号不存在")

        await session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                password_hash=new_hash,
                must_change_password=True,
                token_version=User.token_version + 1,
            )
            .execution_options(synchronize_session=False),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=None,
            action=AuditAction.USER_PASSWORD_RESET,
            entity_type="user",
            entity_id=user_id,
            before_data={"must_change_password": locked.must_change_password},
            after_data={"must_change_password": True, "relogin_required": True},
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    session.expire(locked)
