"""工单数量、处理效率、SLA 达成率与技术员负载统计仓库。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, case, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.tickets import (
    ACTIVE_TICKET_STATUSES,
    TicketPriority,
    TicketStatus,
    TicketType,
)
from app.models import Role, Ticket, TicketSla, User, UserRole

_OPEN_WORK_STATUSES: tuple[str, ...] = (
    TicketStatus.PENDING_ACCEPTANCE.value,
    TicketStatus.ASSIGNED.value,
    TicketStatus.IN_PROGRESS.value,
)
_CANCELLED_OR_REJECTED: tuple[str, ...] = (
    TicketStatus.CANCELLED.value,
    TicketStatus.REJECTED.value,
)


def _to_naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _int_or_zero(value: Any) -> int:
    return int(value) if value is not None else 0


def _rounded_seconds(value: Any) -> int | None:
    if value is None:
        return None
    return max(0, round(float(value)))


def _rate(met: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round(met / total, 4)


@dataclass(frozen=True, slots=True)
class TicketStatsFilters:
    """工单与 SLA 统计查询条件。"""

    created_from: datetime | None = None
    created_to: datetime | None = None
    ticket_type: str | None = None
    priority: str | None = None


@dataclass(frozen=True, slots=True)
class TechnicianStatsFilters:
    """技术员负载统计查询条件。"""

    created_from: datetime | None = None
    created_to: datetime | None = None
    ticket_type: str | None = None
    priority: str | None = None
    include_inactive: bool = False


@dataclass(frozen=True, slots=True)
class TicketStatisticsData:
    """工单数量、效率与 SLA 聚合结果。"""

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


@dataclass(frozen=True, slots=True)
class TechnicianWorkloadData:
    """单个技术员的任务负载与处理效率统计。"""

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


def _response_breached_expr(now: datetime) -> ColumnElement[bool]:
    return and_(
        TicketSla.id.is_not(None),
        or_(
            and_(
                TicketSla.first_response_at.is_not(None),
                TicketSla.first_response_at > TicketSla.response_due_at,
            ),
            and_(
                TicketSla.first_response_at.is_(None),
                Ticket.status.in_(_OPEN_WORK_STATUSES),
                TicketSla.response_due_at <= now,
            ),
            and_(
                TicketSla.first_response_at.is_(None),
                TicketSla.first_resolved_at.is_not(None),
                TicketSla.first_resolved_at > TicketSla.response_due_at,
            ),
        ),
    )


def _resolution_breached_expr(now: datetime) -> ColumnElement[bool]:
    return and_(
        TicketSla.id.is_not(None),
        or_(
            and_(
                TicketSla.first_resolved_at.is_not(None),
                TicketSla.first_resolved_at > TicketSla.resolution_due_at,
            ),
            and_(
                TicketSla.first_resolved_at.is_(None),
                Ticket.status.in_(_OPEN_WORK_STATUSES),
                TicketSla.resolution_due_at <= now,
            ),
        ),
    )


def _sum_when(condition: ColumnElement[bool]) -> Any:
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


class StatisticsRepository:
    """封装工单、SLA 与技术员负载的 MySQL 聚合统计查询。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_ticket_statistics(
        self,
        filters: TicketStatsFilters,
        *,
        now: datetime,
    ) -> TicketStatisticsData:
        """查询符合筛选条件的未软删除工单数量、处理效率及 SLA 指标。"""
        conditions: list[ColumnElement[bool]] = [Ticket.deleted_at.is_(None)]
        created_from = _to_naive_utc(filters.created_from)
        created_to = _to_naive_utc(filters.created_to)
        if created_from is not None:
            conditions.append(Ticket.created_at >= created_from)
        if created_to is not None:
            conditions.append(Ticket.created_at <= created_to)
        if filters.ticket_type is not None:
            conditions.append(Ticket.ticket_type == filters.ticket_type)
        if filters.priority is not None:
            conditions.append(Ticket.priority == filters.priority)

        response_breached = _response_breached_expr(now)
        resolution_breached = _resolution_breached_expr(now)
        overdue_active = and_(
            Ticket.status.in_(tuple(ACTIVE_TICKET_STATUSES)),
            or_(response_breached, resolution_breached),
        )
        response_met = and_(
            TicketSla.id.is_not(None),
            TicketSla.first_response_at.is_not(None),
            TicketSla.first_response_at <= TicketSla.response_due_at,
        )
        response_eval = or_(response_met, response_breached)
        resolution_met = and_(
            TicketSla.id.is_not(None),
            TicketSla.first_resolved_at.is_not(None),
            TicketSla.first_resolved_at <= TicketSla.resolution_due_at,
        )
        resolution_eval = or_(resolution_met, resolution_breached)
        sla_eval = and_(
            TicketSla.id.is_not(None),
            Ticket.status.not_in(_CANCELLED_OR_REJECTED),
            or_(
                TicketSla.first_resolved_at.is_not(None),
                response_breached,
                resolution_breached,
            ),
        )
        sla_met = and_(
            TicketSla.id.is_not(None),
            Ticket.status.not_in(_CANCELLED_OR_REJECTED),
            TicketSla.first_resolved_at.is_not(None),
            TicketSla.first_resolved_at <= TicketSla.resolution_due_at,
            or_(
                and_(
                    TicketSla.first_response_at.is_not(None),
                    TicketSla.first_response_at <= TicketSla.response_due_at,
                ),
                and_(
                    TicketSla.first_response_at.is_(None),
                    TicketSla.first_resolved_at <= TicketSla.response_due_at,
                ),
            ),
        )

        first_response_diff = func.timestampdiff(
            literal_column("SECOND"),
            Ticket.created_at,
            Ticket.first_response_at,
        )
        resolution_diff = func.timestampdiff(
            literal_column("SECOND"),
            Ticket.created_at,
            Ticket.first_resolved_at,
        )

        stmt = (
            select(
                func.count(Ticket.id).label("total_tickets"),
                _sum_when(Ticket.status == TicketStatus.PENDING_ACCEPTANCE.value).label(
                    "pending_acceptance_count",
                ),
                _sum_when(Ticket.status == TicketStatus.ASSIGNED.value).label("assigned_count"),
                _sum_when(Ticket.status == TicketStatus.IN_PROGRESS.value).label(
                    "in_progress_count",
                ),
                _sum_when(Ticket.status == TicketStatus.PENDING_CONFIRMATION.value).label(
                    "pending_confirmation_count",
                ),
                _sum_when(Ticket.status == TicketStatus.CLOSED.value).label("closed_count"),
                _sum_when(Ticket.status == TicketStatus.CANCELLED.value).label("cancelled_count"),
                _sum_when(Ticket.status == TicketStatus.REJECTED.value).label("rejected_count"),
                _sum_when(overdue_active).label("overdue_count"),
                _sum_when(Ticket.ticket_type == TicketType.FAULT.value).label("type_fault"),
                _sum_when(Ticket.ticket_type == TicketType.SOFTWARE.value).label("type_software"),
                _sum_when(Ticket.ticket_type == TicketType.PERMISSION.value).label(
                    "type_permission",
                ),
                _sum_when(Ticket.priority == TicketPriority.LOW.value).label("priority_low"),
                _sum_when(Ticket.priority == TicketPriority.MEDIUM.value).label("priority_medium"),
                _sum_when(Ticket.priority == TicketPriority.HIGH.value).label("priority_high"),
                _sum_when(Ticket.priority == TicketPriority.URGENT.value).label("priority_urgent"),
                func.avg(
                    case((Ticket.first_response_at.is_not(None), first_response_diff), else_=None),
                ).label("avg_first_response_seconds"),
                func.avg(
                    case((Ticket.first_resolved_at.is_not(None), resolution_diff), else_=None),
                ).label("avg_resolution_seconds"),
                _sum_when(response_eval).label("response_sla_total"),
                _sum_when(response_met).label("response_sla_met"),
                _sum_when(resolution_eval).label("resolution_sla_total"),
                _sum_when(resolution_met).label("resolution_sla_met"),
                _sum_when(sla_eval).label("sla_evaluated_tickets"),
                _sum_when(sla_met).label("sla_met_tickets"),
            )
            .select_from(Ticket)
            .outerjoin(TicketSla, TicketSla.ticket_id == Ticket.id)
            .where(*conditions)
        )
        row = (await self._session.execute(stmt)).mappings().one()

        pending_acceptance = _int_or_zero(row["pending_acceptance_count"])
        assigned = _int_or_zero(row["assigned_count"])
        in_progress = _int_or_zero(row["in_progress_count"])
        pending_confirmation = _int_or_zero(row["pending_confirmation_count"])
        closed = _int_or_zero(row["closed_count"])
        cancelled = _int_or_zero(row["cancelled_count"])
        rejected = _int_or_zero(row["rejected_count"])
        response_total = _int_or_zero(row["response_sla_total"])
        response_met_cnt = _int_or_zero(row["response_sla_met"])
        resolution_total = _int_or_zero(row["resolution_sla_total"])
        resolution_met_cnt = _int_or_zero(row["resolution_sla_met"])
        sla_eval_cnt = _int_or_zero(row["sla_evaluated_tickets"])
        sla_met_cnt = _int_or_zero(row["sla_met_tickets"])

        return TicketStatisticsData(
            total_tickets=_int_or_zero(row["total_tickets"]),
            pending_acceptance_count=pending_acceptance,
            assigned_count=assigned,
            in_progress_count=in_progress,
            pending_count=pending_acceptance + assigned + in_progress,
            pending_confirmation_count=pending_confirmation,
            closed_count=closed,
            cancelled_count=cancelled,
            rejected_count=rejected,
            overdue_count=_int_or_zero(row["overdue_count"]),
            by_status={
                TicketStatus.PENDING_ACCEPTANCE.value: pending_acceptance,
                TicketStatus.ASSIGNED.value: assigned,
                TicketStatus.IN_PROGRESS.value: in_progress,
                TicketStatus.PENDING_CONFIRMATION.value: pending_confirmation,
                TicketStatus.CLOSED.value: closed,
                TicketStatus.CANCELLED.value: cancelled,
                TicketStatus.REJECTED.value: rejected,
            },
            by_type={
                TicketType.FAULT.value: _int_or_zero(row["type_fault"]),
                TicketType.SOFTWARE.value: _int_or_zero(row["type_software"]),
                TicketType.PERMISSION.value: _int_or_zero(row["type_permission"]),
            },
            by_priority={
                TicketPriority.LOW.value: _int_or_zero(row["priority_low"]),
                TicketPriority.MEDIUM.value: _int_or_zero(row["priority_medium"]),
                TicketPriority.HIGH.value: _int_or_zero(row["priority_high"]),
                TicketPriority.URGENT.value: _int_or_zero(row["priority_urgent"]),
            },
            avg_first_response_seconds=_rounded_seconds(row["avg_first_response_seconds"]),
            avg_resolution_seconds=_rounded_seconds(row["avg_resolution_seconds"]),
            response_sla_total=response_total,
            response_sla_met=response_met_cnt,
            response_sla_compliance_rate=_rate(response_met_cnt, response_total),
            resolution_sla_total=resolution_total,
            resolution_sla_met=resolution_met_cnt,
            resolution_sla_compliance_rate=_rate(resolution_met_cnt, resolution_total),
            sla_evaluated_tickets=sla_eval_cnt,
            sla_met_tickets=sla_met_cnt,
            sla_compliance_rate=_rate(sla_met_cnt, sla_eval_cnt),
        )

    async def get_technician_workload(
        self,
        filters: TechnicianStatsFilters,
        *,
        now: datetime,
    ) -> list[TechnicianWorkloadData]:
        """按技术人员统计当前负责工单负载、超时量与平均响应/解决耗时。"""
        ticket_join_conditions: list[ColumnElement[bool]] = [
            Ticket.assignee_id == User.id,
            Ticket.deleted_at.is_(None),
        ]
        created_from = _to_naive_utc(filters.created_from)
        created_to = _to_naive_utc(filters.created_to)
        if created_from is not None:
            ticket_join_conditions.append(Ticket.created_at >= created_from)
        if created_to is not None:
            ticket_join_conditions.append(Ticket.created_at <= created_to)
        if filters.ticket_type is not None:
            ticket_join_conditions.append(Ticket.ticket_type == filters.ticket_type)
        if filters.priority is not None:
            ticket_join_conditions.append(Ticket.priority == filters.priority)

        user_conditions: list[ColumnElement[bool]] = [Role.code == "technician"]
        if not filters.include_inactive:
            user_conditions.append(User.is_active.is_(True))

        overdue_active = and_(
            Ticket.id.is_not(None),
            Ticket.status.in_(tuple(ACTIVE_TICKET_STATUSES)),
            or_(_response_breached_expr(now), _resolution_breached_expr(now)),
        )
        first_response_diff = func.timestampdiff(
            literal_column("SECOND"),
            Ticket.created_at,
            Ticket.first_response_at,
        )
        resolution_diff = func.timestampdiff(
            literal_column("SECOND"),
            Ticket.created_at,
            Ticket.first_resolved_at,
        )
        active_expr = _sum_when(
            Ticket.status.in_((TicketStatus.ASSIGNED.value, TicketStatus.IN_PROGRESS.value)),
        )

        stmt = (
            select(
                User.id.label("technician_id"),
                User.username.label("username"),
                User.email.label("email"),
                User.is_active.label("is_active"),
                _sum_when(Ticket.status == TicketStatus.ASSIGNED.value).label("assigned_count"),
                _sum_when(Ticket.status == TicketStatus.IN_PROGRESS.value).label(
                    "in_progress_count",
                ),
                _sum_when(Ticket.status == TicketStatus.PENDING_CONFIRMATION.value).label(
                    "pending_confirmation_count",
                ),
                active_expr.label("active_count"),
                _sum_when(Ticket.status == TicketStatus.CLOSED.value).label("closed_count"),
                func.count(Ticket.id).label("total_assigned_count"),
                _sum_when(overdue_active).label("overdue_count"),
                func.avg(
                    case((Ticket.first_response_at.is_not(None), first_response_diff), else_=None),
                ).label("avg_first_response_seconds"),
                func.avg(
                    case((Ticket.first_resolved_at.is_not(None), resolution_diff), else_=None),
                ).label("avg_resolution_seconds"),
            )
            .select_from(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .outerjoin(Ticket, and_(*ticket_join_conditions))
            .outerjoin(TicketSla, TicketSla.ticket_id == Ticket.id)
            .where(*user_conditions)
            .group_by(User.id, User.username, User.email, User.is_active)
            .order_by(active_expr.desc(), User.id.asc())
        )
        rows = (await self._session.execute(stmt)).mappings().all()
        return [
            TechnicianWorkloadData(
                technician_id=int(row["technician_id"]),
                username=str(row["username"]),
                email=str(row["email"]),
                is_active=bool(row["is_active"]),
                assigned_count=_int_or_zero(row["assigned_count"]),
                in_progress_count=_int_or_zero(row["in_progress_count"]),
                pending_confirmation_count=_int_or_zero(row["pending_confirmation_count"]),
                active_count=_int_or_zero(row["active_count"]),
                closed_count=_int_or_zero(row["closed_count"]),
                total_assigned_count=_int_or_zero(row["total_assigned_count"]),
                overdue_count=_int_or_zero(row["overdue_count"]),
                avg_first_response_seconds=_rounded_seconds(row["avg_first_response_seconds"]),
                avg_resolution_seconds=_rounded_seconds(row["avg_resolution_seconds"]),
            )
            for row in rows
        ]
