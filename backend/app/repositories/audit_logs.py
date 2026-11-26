"""只读审计日志分页筛选仓库。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import AuditLog


def _to_naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


@dataclass(frozen=True, slots=True)
class AuditLogFilters:
    """审计日志分页与多维度筛选条件。"""

    page: int = 1
    page_size: int = 20
    ticket_id: int | None = None
    actor_id: int | None = None
    action: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None


class AuditLogRepository:
    """严格只读的审计日志查询仓库。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_audit_logs(
        self,
        filters: AuditLogFilters,
    ) -> tuple[list[AuditLog], int]:
        """按工单、操作人、动作和时间范围分页返回审计日志（按 created_at/id 倒序）。"""
        conditions: list[ColumnElement[bool]] = []
        if filters.ticket_id is not None:
            conditions.append(AuditLog.ticket_id == filters.ticket_id)
        if filters.actor_id is not None:
            conditions.append(AuditLog.actor_id == filters.actor_id)
        if filters.action is not None:
            conditions.append(AuditLog.action == filters.action)

        created_from = _to_naive_utc(filters.created_from)
        created_to = _to_naive_utc(filters.created_to)
        if created_from is not None:
            conditions.append(AuditLog.created_at >= created_from)
        if created_to is not None:
            conditions.append(AuditLog.created_at <= created_to)

        total = await self._session.scalar(
            select(func.count()).select_from(AuditLog).where(*conditions),
        )
        entries = await self._session.scalars(
            select(AuditLog)
            .options(selectinload(AuditLog.actor))
            .where(*conditions)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((filters.page - 1) * filters.page_size)
            .limit(filters.page_size),
        )
        return list(entries.all()), int(total or 0)
