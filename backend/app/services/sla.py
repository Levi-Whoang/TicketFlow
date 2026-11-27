"""SLA 规则管理与工单建单 SLA 快照服务。"""

from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError, BusinessConflictError, ErrorCode, ResourceNotFoundError
from app.domain.sla import DEFAULT_SLA_RULE_MAP, compute_sla_deadlines
from app.domain.tickets import TicketPriority, TicketType
from app.models import SlaRule, TicketSla, User
from app.repositories.sla import SlaRepository
from app.services.audit import AuditAction, append_audit_log


def _validate_rule_consistency(
    *,
    response_minutes: int,
    resolution_minutes: int,
    warning_before_minutes: int,
) -> None:
    if response_minutes <= 0 or resolution_minutes <= 0 or warning_before_minutes <= 0:
        raise ApiError("SLA 时长必须为正整数", code=ErrorCode.VALIDATION_ERROR, status_code=422)
    if resolution_minutes < response_minutes:
        raise ApiError(
            "解决时限不能小于响应时限",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    if warning_before_minutes >= response_minutes:
        raise ApiError(
            "预警提前量必须小于响应时限",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )


def _sla_rule_snapshot(rule: SlaRule) -> dict[str, object]:
    return {
        "ticket_type": rule.ticket_type,
        "priority": rule.priority,
        "response_minutes": rule.response_minutes,
        "resolution_minutes": rule.resolution_minutes,
        "warning_before_minutes": rule.warning_before_minutes,
        "is_enabled": rule.is_enabled,
    }


async def append_ticket_sla_snapshot(
    session: AsyncSession,
    *,
    ticket_id: int,
    ticket_type: str,
    priority: str,
    created_at: datetime,
) -> TicketSla | None:
    """建单时按当前 SLA 规则固化独立快照；若规则存在但已停用则不创建 SLA 快照。"""
    rule = await SlaRepository(session).get_rule_by_type_and_priority(ticket_type, priority)
    if rule is not None:
        if not rule.is_enabled:
            return None
        response_minutes = rule.response_minutes
        resolution_minutes = rule.resolution_minutes
        warning_before_minutes = rule.warning_before_minutes
        sla_rule_id: int | None = rule.id
    else:
        fallback = DEFAULT_SLA_RULE_MAP[(ticket_type, priority)]
        response_minutes = fallback.response_minutes
        resolution_minutes = fallback.resolution_minutes
        warning_before_minutes = fallback.warning_before_minutes
        sla_rule_id = None

    deadlines = compute_sla_deadlines(
        created_at=created_at,
        response_minutes=response_minutes,
        resolution_minutes=resolution_minutes,
        warning_before_minutes=warning_before_minutes,
    )
    snapshot = TicketSla(
        ticket_id=ticket_id,
        sla_rule_id=sla_rule_id,
        response_due_at=deadlines.response_due_at,
        resolution_due_at=deadlines.resolution_due_at,
        warning_before_minutes=deadlines.warning_before_minutes,
        first_response_at=None,
        first_resolved_at=None,
    )
    session.add(snapshot)
    return snapshot


async def list_sla_rules(
    session: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[SlaRule], int]:
    return await SlaRepository(session).list_rules(page=page, page_size=page_size)


async def create_sla_rule(
    session: AsyncSession,
    *,
    ticket_type: TicketType,
    priority: TicketPriority,
    response_minutes: int,
    resolution_minutes: int,
    warning_before_minutes: int,
    is_enabled: bool = True,
    actor: User | None = None,
    request_id: str | None = None,
) -> SlaRule:
    _validate_rule_consistency(
        response_minutes=response_minutes,
        resolution_minutes=resolution_minutes,
        warning_before_minutes=warning_before_minutes,
    )
    rule = SlaRule(
        ticket_type=ticket_type.value,
        priority=priority.value,
        response_minutes=response_minutes,
        resolution_minutes=resolution_minutes,
        warning_before_minutes=warning_before_minutes,
        is_enabled=is_enabled,
    )
    session.add(rule)
    try:
        await session.flush()
        append_audit_log(
            session,
            actor_id=actor.id if actor is not None else None,
            ticket_id=None,
            action=AuditAction.SLA_RULE_CREATED,
            entity_type="sla_rule",
            entity_id=rule.id,
            before_data=None,
            after_data=_sla_rule_snapshot(rule),
            request_id=request_id,
        )
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise BusinessConflictError("相同工单类型与优先级的 SLA 规则已存在") from None
    except Exception:
        await session.rollback()
        raise
    await session.refresh(rule)
    return rule


async def update_sla_rule(
    session: AsyncSession,
    rule_id: int,
    *,
    response_minutes: int | None = None,
    resolution_minutes: int | None = None,
    warning_before_minutes: int | None = None,
    is_enabled: bool | None = None,
    actor: User | None = None,
    request_id: str | None = None,
) -> SlaRule:
    """修改 SLA 规则模板并写入审计日志；只作用于后续新建工单，绝不修改既有快照。"""
    rule = await SlaRepository(session).get_rule(rule_id)
    if rule is None:
        raise ResourceNotFoundError("SLA 规则不存在")

    before = _sla_rule_snapshot(rule)
    next_response = response_minutes if response_minutes is not None else rule.response_minutes
    next_resolution = (
        resolution_minutes if resolution_minutes is not None else rule.resolution_minutes
    )
    next_warning = (
        warning_before_minutes
        if warning_before_minutes is not None
        else rule.warning_before_minutes
    )
    _validate_rule_consistency(
        response_minutes=next_response,
        resolution_minutes=next_resolution,
        warning_before_minutes=next_warning,
    )

    rule.response_minutes = next_response
    rule.resolution_minutes = next_resolution
    rule.warning_before_minutes = next_warning
    if is_enabled is not None:
        rule.is_enabled = is_enabled
    append_audit_log(
        session,
        actor_id=actor.id if actor is not None else None,
        ticket_id=None,
        action=AuditAction.SLA_RULE_UPDATED,
        entity_type="sla_rule",
        entity_id=rule.id,
        before_data=before,
        after_data=_sla_rule_snapshot(rule),
        request_id=request_id,
    )
    await session.commit()
    await session.refresh(rule)
    return rule
