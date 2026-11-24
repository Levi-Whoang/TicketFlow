"""审计日志追加写入辅助函数（与调用方业务操作共享同一事务）。"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def append_audit_log(
    session: AsyncSession,
    *,
    actor_id: int | None,
    ticket_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int,
    before_data: dict[str, Any] | None = None,
    after_data: dict[str, Any] | None = None,
    reason: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """向当前数据库会话追加一条不可变审计记录，由上层用例统一提交。"""
    entry = AuditLog(
        actor_id=actor_id,
        ticket_id=ticket_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_data=before_data,
        after_data=after_data,
        reason=reason,
        request_id=request_id,
    )
    session.add(entry)
    return entry
