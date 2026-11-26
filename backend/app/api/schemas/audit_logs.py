"""管理员只读审计日志查询请求与响应模型。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.schemas.users import PaginationResponse
from app.models import AuditLog
from app.services.audit import AuditAction


def _to_utc_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _ensure_tz_aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间参数必须包含时区信息（例如 2026-11-26T00:00:00Z）")
    return value.astimezone(UTC)


class AuditLogFilterParams(BaseModel):
    """审计日志分页与筛选参数。"""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    ticket_id: int | None = Field(default=None, ge=1)
    actor_id: int | None = Field(default=None, ge=1)
    action: AuditAction | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None

    @field_validator("created_from", "created_to")
    @classmethod
    def _validate_tz(cls, value: datetime | None) -> datetime | None:
        return _ensure_tz_aware_utc(value)

    @model_validator(mode="after")
    def _validate_range(self) -> AuditLogFilterParams:
        if (
            self.created_from is not None
            and self.created_to is not None
            and self.created_from > self.created_to
        ):
            raise ValueError("created_from 不能晚于 created_to")
        return self


class AuditLogItemResponse(BaseModel):
    """单条只读审计日志响应。"""

    model_config = ConfigDict(extra="forbid")

    id: int
    actor_id: int | None
    actor_username: str | None
    ticket_id: int | None
    action: str
    entity_type: str
    entity_id: int
    before_data: dict[str, Any] | None
    after_data: dict[str, Any] | None
    reason: str | None
    request_id: str | None
    created_at: datetime

    @classmethod
    def from_audit_log(cls, entry: AuditLog) -> AuditLogItemResponse:
        return cls(
            id=entry.id,
            actor_id=entry.actor_id,
            actor_username=entry.actor.username if entry.actor is not None else None,
            ticket_id=entry.ticket_id,
            action=entry.action,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            before_data=entry.before_data,
            after_data=entry.after_data,
            reason=entry.reason,
            request_id=entry.request_id,
            created_at=_to_utc_aware(entry.created_at),
        )


class AuditLogListResponse(BaseModel):
    """只读审计日志分页列表响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[AuditLogItemResponse]
    pagination: PaginationResponse
