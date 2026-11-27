"""管理员工单、SLA 与技术员负载统计请求与响应模型。"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.domain.tickets import TicketPriority, TicketType
from app.repositories.statistics import TechnicianWorkloadData, TicketStatisticsData


def _ensure_tz_aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间参数必须包含时区信息（例如 2026-11-26T00:00:00Z）")
    return value.astimezone(UTC)


class TicketStatisticsFilterParams(BaseModel):
    """工单与 SLA 统计筛选参数。"""

    created_from: datetime | None = None
    created_to: datetime | None = None
    ticket_type: TicketType | None = None
    priority: TicketPriority | None = None

    @field_validator("created_from", "created_to")
    @classmethod
    def _validate_tz(cls, value: datetime | None) -> datetime | None:
        return _ensure_tz_aware_utc(value)

    @model_validator(mode="after")
    def _validate_range(self) -> TicketStatisticsFilterParams:
        if (
            self.created_from is not None
            and self.created_to is not None
            and self.created_from > self.created_to
        ):
            raise ValueError("created_from 不能晚于 created_to")
        return self


class TechnicianStatisticsFilterParams(BaseModel):
    """技术员负载统计筛选参数。"""

    created_from: datetime | None = None
    created_to: datetime | None = None
    ticket_type: TicketType | None = None
    priority: TicketPriority | None = None
    include_inactive: bool = False

    @field_validator("created_from", "created_to")
    @classmethod
    def _validate_tz(cls, value: datetime | None) -> datetime | None:
        return _ensure_tz_aware_utc(value)

    @model_validator(mode="after")
    def _validate_range(self) -> TechnicianStatisticsFilterParams:
        if (
            self.created_from is not None
            and self.created_to is not None
            and self.created_from > self.created_to
        ):
            raise ValueError("created_from 不能晚于 created_to")
        return self


class TicketStatisticsResponse(BaseModel):
    """工单数量、处理效率与 SLA 达成率响应。"""

    model_config = ConfigDict(extra="forbid")

    total_tickets: int
    pending_acceptance_count: int
    assigned_count: int
    in_progress_count: int
    pending_count: int
    pending_confirmation_count: int
    closed_count: int
    cancelled_count: int
    rejected_count: int
    overdue_count: int
    by_status: dict[str, int]
    by_type: dict[str, int]
    by_priority: dict[str, int]
    avg_first_response_seconds: int | None
    avg_resolution_seconds: int | None
    response_sla_total: int
    response_sla_met: int
    response_sla_compliance_rate: float | None
    resolution_sla_total: int
    resolution_sla_met: int
    resolution_sla_compliance_rate: float | None
    sla_evaluated_tickets: int
    sla_met_tickets: int
    sla_compliance_rate: float | None

    @classmethod
    def from_data(cls, data: TicketStatisticsData) -> TicketStatisticsResponse:
        return cls(
            total_tickets=data.total_tickets,
            pending_acceptance_count=data.pending_acceptance_count,
            assigned_count=data.assigned_count,
            in_progress_count=data.in_progress_count,
            pending_count=data.pending_count,
            pending_confirmation_count=data.pending_confirmation_count,
            closed_count=data.closed_count,
            cancelled_count=data.cancelled_count,
            rejected_count=data.rejected_count,
            overdue_count=data.overdue_count,
            by_status=data.by_status,
            by_type=data.by_type,
            by_priority=data.by_priority,
            avg_first_response_seconds=data.avg_first_response_seconds,
            avg_resolution_seconds=data.avg_resolution_seconds,
            response_sla_total=data.response_sla_total,
            response_sla_met=data.response_sla_met,
            response_sla_compliance_rate=data.response_sla_compliance_rate,
            resolution_sla_total=data.resolution_sla_total,
            resolution_sla_met=data.resolution_sla_met,
            resolution_sla_compliance_rate=data.resolution_sla_compliance_rate,
            sla_evaluated_tickets=data.sla_evaluated_tickets,
            sla_met_tickets=data.sla_met_tickets,
            sla_compliance_rate=data.sla_compliance_rate,
        )


class TechnicianWorkloadItemResponse(BaseModel):
    """单个技术人员的任务负载响应项。"""

    model_config = ConfigDict(extra="forbid")

    technician_id: int
    username: str
    email: str
    is_active: bool
    assigned_count: int
    in_progress_count: int
    pending_confirmation_count: int
    active_count: int
    closed_count: int
    total_assigned_count: int
    overdue_count: int
    avg_first_response_seconds: int | None
    avg_resolution_seconds: int | None

    @classmethod
    def from_data(cls, data: TechnicianWorkloadData) -> TechnicianWorkloadItemResponse:
        return cls(
            technician_id=data.technician_id,
            username=data.username,
            email=data.email,
            is_active=data.is_active,
            assigned_count=data.assigned_count,
            in_progress_count=data.in_progress_count,
            pending_confirmation_count=data.pending_confirmation_count,
            active_count=data.active_count,
            closed_count=data.closed_count,
            total_assigned_count=data.total_assigned_count,
            overdue_count=data.overdue_count,
            avg_first_response_seconds=data.avg_first_response_seconds,
            avg_resolution_seconds=data.avg_resolution_seconds,
        )


class TechnicianStatisticsResponse(BaseModel):
    """技术人员负载列表响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[TechnicianWorkloadItemResponse]
