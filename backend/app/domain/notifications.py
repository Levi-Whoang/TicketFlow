"""站内通知领域类型定义。"""

from enum import StrEnum


class NotificationType(StrEnum):
    """站内通知事件类型枚举。"""

    TICKET_ASSIGNED = "ticket_assigned"
    TICKET_CLAIMED = "ticket_claimed"
    TICKET_TRANSFERRED = "ticket_transferred"
    TICKET_COMMENTED = "ticket_commented"
    TICKET_RESOLVED = "ticket_resolved"
    TICKET_CLOSED = "ticket_closed"
    TICKET_REOPENED = "ticket_reopened"
    SLA_RESPONSE_WARNING = "sla_response_warning"
    SLA_RESPONSE_BREACHED = "sla_response_breached"
    SLA_RESOLUTION_WARNING = "sla_resolution_warning"
    SLA_RESOLUTION_BREACHED = "sla_resolution_breached"
