"""管理员 SLA 规则配置与工单 SLA 快照接口模型。"""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from app.api.schemas.users import PaginationResponse
from app.domain.tickets import TicketPriority, TicketType
from app.models import SlaRule, TicketSla


def _format_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    else:
        value = value.astimezone(UTC)
    return value.isoformat().replace("+00:00", "Z")


class SlaRuleCreateRequest(BaseModel):
    """创建 SLA 规则模板请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "ticket_type": "fault",
                    "priority": "urgent",
                    "response_minutes": 15,
                    "resolution_minutes": 60,
                    "warning_before_minutes": 10,
                    "is_enabled": True,
                },
            ],
        },
    )

    ticket_type: TicketType
    priority: TicketPriority
    response_minutes: int = Field(gt=0, le=43200, description="首次响应时限（正整数分钟）")
    resolution_minutes: int = Field(gt=0, le=43200, description="解决时限（正整数分钟）")
    warning_before_minutes: int = Field(gt=0, le=43200, description="预警提前量（正整数分钟）")
    is_enabled: bool = True

    @model_validator(mode="after")
    def validate_durations(self) -> "SlaRuleCreateRequest":
        if self.resolution_minutes < self.response_minutes:
            raise ValueError("解决时限不能小于响应时限")
        if self.warning_before_minutes >= self.response_minutes:
            raise ValueError("预警提前量必须小于响应时限")
        return self


class SlaRuleUpdateRequest(BaseModel):
    """修改 SLA 规则模板请求（仅影响后续新建工单）。"""

    model_config = ConfigDict(extra="forbid")

    response_minutes: int | None = Field(default=None, gt=0, le=43200)
    resolution_minutes: int | None = Field(default=None, gt=0, le=43200)
    warning_before_minutes: int | None = Field(default=None, gt=0, le=43200)
    is_enabled: bool | None = None

    @model_validator(mode="after")
    def require_any_field(self) -> "SlaRuleUpdateRequest":
        if (
            self.response_minutes is None
            and self.resolution_minutes is None
            and self.warning_before_minutes is None
            and self.is_enabled is None
        ):
            raise ValueError("至少需要提供一个待更新字段")
        return self


class SlaRuleResponse(BaseModel):
    """SLA 规则响应模型。"""

    id: int
    ticket_type: TicketType
    priority: TicketPriority
    response_minutes: int
    resolution_minutes: int
    warning_before_minutes: int
    is_enabled: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_rule(cls, rule: SlaRule) -> "SlaRuleResponse":
        return cls(
            id=rule.id,
            ticket_type=TicketType(rule.ticket_type),
            priority=TicketPriority(rule.priority),
            response_minutes=rule.response_minutes,
            resolution_minutes=rule.resolution_minutes,
            warning_before_minutes=rule.warning_before_minutes,
            is_enabled=rule.is_enabled,
            created_at=rule.created_at,
            updated_at=rule.updated_at,
        )

    @field_serializer("created_at", "updated_at")
    def serialize_times(self, value: datetime) -> str | None:
        return _format_utc(value)


class SlaRuleListResponse(BaseModel):
    """SLA 规则分页列表响应。"""

    items: list[SlaRuleResponse]
    pagination: PaginationResponse


class TicketSlaSummaryResponse(BaseModel):
    """工单详情中嵌入的固化 SLA 快照信息。"""

    response_due_at: datetime
    resolution_due_at: datetime
    warning_before_minutes: int
    first_response_at: datetime | None
    first_resolved_at: datetime | None

    @classmethod
    def from_ticket_sla(cls, sla: TicketSla) -> "TicketSlaSummaryResponse":
        return cls(
            response_due_at=sla.response_due_at,
            resolution_due_at=sla.resolution_due_at,
            warning_before_minutes=sla.warning_before_minutes,
            first_response_at=sla.first_response_at,
            first_resolved_at=sla.first_resolved_at,
        )

    @field_serializer(
        "response_due_at", "resolution_due_at", "first_response_at", "first_resolved_at"
    )
    def serialize_times(self, value: datetime | None) -> str | None:
        return _format_utc(value)
