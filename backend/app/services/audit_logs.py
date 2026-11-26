"""管理员只读审计日志查询服务。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_user_role_codes
from app.core.errors import AuthorizationError
from app.models import AuditLog, User
from app.repositories.audit_logs import AuditLogFilters, AuditLogRepository


async def list_audit_logs(
    session: AsyncSession,
    actor: User,
    filters: AuditLogFilters,
) -> tuple[list[AuditLog], int]:
    """管理员按工单、操作人、动作和时间分页查询只读审计记录。"""
    if "admin" not in get_user_role_codes(actor):
        raise AuthorizationError()
    return await AuditLogRepository(session).list_audit_logs(filters)
