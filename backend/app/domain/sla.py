"""SLA 枚举、默认规则表与纯截止时间/触发判定函数（无框架或数据库依赖）。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.tickets import TicketPriority, TicketType


class SlaType(StrEnum):
    """SLA 指标类型。"""

    RESPONSE = "response"
    RESOLUTION = "resolution"


class SlaEventType(StrEnum):
    """SLA 提醒事件类型。"""

    WARNING = "warning"
    BREACHED = "breached"


@dataclass(frozen=True, slots=True)
class SlaRuleSpec:
    """单条 SLA 默认配置规格（自然时间分钟数）。"""

    ticket_type: TicketType
    priority: TicketPriority
    response_minutes: int
    resolution_minutes: int
    warning_before_minutes: int


@dataclass(frozen=True, slots=True)
class SlaDeadlines:
    """工单建单时固化的响应与解决截止时间。"""

    response_due_at: datetime
    resolution_due_at: datetime
    warning_before_minutes: int


@dataclass(frozen=True, slots=True)
class SlaCandidateEvent:
    """扫描时判定应当触发的一条 SLA 事件候选。"""

    sla_type: SlaType
    event_type: SlaEventType
    deadline_at: datetime


_PRIORITY_MINUTES: dict[TicketPriority, tuple[int, int, int]] = {
    TicketPriority.URGENT: (15, 60, 10),
    TicketPriority.HIGH: (30, 240, 15),
    TicketPriority.MEDIUM: (60, 480, 30),
    TicketPriority.LOW: (120, 1440, 60),
}

DEFAULT_SLA_RULES: tuple[SlaRuleSpec, ...] = tuple(
    SlaRuleSpec(
        ticket_type=t_type,
        priority=prio,
        response_minutes=mins[0],
        resolution_minutes=mins[1],
        warning_before_minutes=mins[2],
    )
    for t_type in TicketType
    for prio, mins in _PRIORITY_MINUTES.items()
)

DEFAULT_SLA_RULE_MAP: dict[tuple[str, str], SlaRuleSpec] = {
    (spec.ticket_type.value, spec.priority.value): spec for spec in DEFAULT_SLA_RULES
}


def compute_sla_deadlines(
    *,
    created_at: datetime,
    response_minutes: int,
    resolution_minutes: int,
    warning_before_minutes: int,
) -> SlaDeadlines:
    """按自然时间计算工单响应与解决截止时间。"""
    return SlaDeadlines(
        response_due_at=created_at + timedelta(minutes=response_minutes),
        resolution_due_at=created_at + timedelta(minutes=resolution_minutes),
        warning_before_minutes=warning_before_minutes,
    )


def evaluate_due_sla_events(
    *,
    now: datetime,
    response_due_at: datetime,
    resolution_due_at: datetime,
    warning_before_minutes: int,
    first_response_at: datetime | None,
    first_resolved_at: datetime | None,
) -> list[SlaCandidateEvent]:
    """根据当前时间和已达成时间戳返回应当触发的预警或超时事件列表。"""
    events: list[SlaCandidateEvent] = []
    warning_window = timedelta(minutes=warning_before_minutes)

    if first_response_at is None:
        if now >= response_due_at:
            events.append(
                SlaCandidateEvent(
                    sla_type=SlaType.RESPONSE,
                    event_type=SlaEventType.BREACHED,
                    deadline_at=response_due_at,
                ),
            )
        elif now >= response_due_at - warning_window:
            events.append(
                SlaCandidateEvent(
                    sla_type=SlaType.RESPONSE,
                    event_type=SlaEventType.WARNING,
                    deadline_at=response_due_at,
                ),
            )

    if first_resolved_at is None:
        if now >= resolution_due_at:
            events.append(
                SlaCandidateEvent(
                    sla_type=SlaType.RESOLUTION,
                    event_type=SlaEventType.BREACHED,
                    deadline_at=resolution_due_at,
                ),
            )
        elif now >= resolution_due_at - warning_window:
            events.append(
                SlaCandidateEvent(
                    sla_type=SlaType.RESOLUTION,
                    event_type=SlaEventType.WARNING,
                    deadline_at=resolution_due_at,
                ),
            )

    return events
