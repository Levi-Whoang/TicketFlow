"""工单领域枚举、状态分组与纯权限/可见性规则。"""

from enum import StrEnum


class TicketType(StrEnum):
    """工单类型枚举。"""

    FAULT = "fault"
    SOFTWARE = "software"
    PERMISSION = "permission"


class TicketPriority(StrEnum):
    """工单优先级枚举。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(StrEnum):
    """工单状态枚举。"""

    PENDING_ACCEPTANCE = "pending_acceptance"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    PENDING_CONFIRMATION = "pending_confirmation"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


class CommentVisibility(StrEnum):
    """工单评论可见级别枚举。"""

    PUBLIC = "public"
    INTERNAL = "internal"


PRIORITY_ORDER_RANK: dict[str, int] = {
    TicketPriority.LOW.value: 1,
    TicketPriority.MEDIUM.value: 2,
    TicketPriority.HIGH.value: 3,
    TicketPriority.URGENT.value: 4,
}

ACTIVE_TICKET_STATUSES: frozenset[str] = frozenset(
    {
        TicketStatus.PENDING_ACCEPTANCE.value,
        TicketStatus.ASSIGNED.value,
        TicketStatus.IN_PROGRESS.value,
        TicketStatus.PENDING_CONFIRMATION.value,
    },
)

TERMINAL_TICKET_STATUSES: frozenset[str] = frozenset(
    {
        TicketStatus.CLOSED.value,
        TicketStatus.CANCELLED.value,
        TicketStatus.REJECTED.value,
    },
)

INTERNAL_NOTE_ALLOWED_STATUSES: frozenset[str] = frozenset(
    {
        TicketStatus.ASSIGNED.value,
        TicketStatus.IN_PROGRESS.value,
        TicketStatus.PENDING_CONFIRMATION.value,
    },
)


def can_view_ticket(
    *,
    status: str,
    submitted_by_id: int,
    assignee_id: int | None,
    is_deleted: bool,
    user_id: int,
    role_codes: set[str],
) -> bool:
    """按多角色并集判断当前用户是否可见该工单。"""
    if is_deleted:
        return False
    if "admin" in role_codes:
        return True
    if submitted_by_id == user_id:
        return True
    if "technician" in role_codes:
        if assignee_id == user_id:
            return True
        if status == TicketStatus.PENDING_ACCEPTANCE.value and assignee_id is None:
            return True
    return False


def can_view_internal_comments(
    *,
    assignee_id: int | None,
    user_id: int,
    role_codes: set[str],
) -> bool:
    """仅管理员或当前负责的技术人员可查看内部备注。"""
    if "admin" in role_codes:
        return True
    return "technician" in role_codes and assignee_id == user_id
