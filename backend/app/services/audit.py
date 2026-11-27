"""只追加持久审计日志服务（与调用方业务操作共享同一事务，不提供修改或删除入口）。"""

from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


class AuditAction(StrEnum):
    """工单与高危管理操作审计动作枚举（对齐 docs/state-machine.md §9.2 与产品需求 §4.6）。"""

    TICKET_CREATED = "ticket.created"
    TICKET_UPDATED = "ticket.updated"
    TICKET_ASSIGNED = "ticket.assigned"
    TICKET_CLAIMED = "ticket.claimed"
    TICKET_TRANSFERRED = "ticket.transferred"
    TICKET_STARTED = "ticket.started"
    TICKET_RESOLVED = "ticket.resolved"
    TICKET_CLOSED = "ticket.closed"
    TICKET_REOPENED = "ticket.reopened"
    TICKET_CANCELLED = "ticket.cancelled"
    TICKET_REJECTED = "ticket.rejected"
    TICKET_PRIORITY_CHANGED = "ticket.priority_changed"
    TICKET_SOFT_DELETED = "ticket.soft_deleted"
    TICKET_COMMENT_ADDED = "ticket.comment_added"
    TICKET_INTERNAL_NOTE_ADDED = "ticket.internal_note_added"
    USER_CREATED = "user.created"
    USER_STATUS_CHANGED = "user.status_changed"
    USER_ROLES_UPDATED = "user.roles_updated"
    USER_PASSWORD_RESET = "user.password_reset"
    SLA_RULE_CREATED = "sla_rule.created"
    SLA_RULE_UPDATED = "sla_rule.updated"


def append_audit_log(
    session: AsyncSession,
    *,
    actor_id: int | None,
    ticket_id: int | None,
    action: AuditAction | str,
    entity_type: str,
    entity_id: int,
    before_data: dict[str, Any] | None = None,
    after_data: dict[str, Any] | None = None,
    reason: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """校验动作代码并向当前会话追加一条不可变审计记录，由上层事务统一提交或回滚。"""
    resolved_action = AuditAction(action).value
    entry = AuditLog(
        actor_id=actor_id,
        ticket_id=ticket_id,
        action=resolved_action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_data=before_data,
        after_data=after_data,
        reason=reason,
        request_id=request_id,
    )
    session.add(entry)
    return entry
