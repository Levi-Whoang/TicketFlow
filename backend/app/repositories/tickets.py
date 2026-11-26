"""工单与评论数据访问仓库（不主动提交业务事务）。"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import (
    ColumnElement,
    Select,
    UnaryExpression,
    and_,
    case,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domain.tickets import (
    PRIORITY_ORDER_RANK,
    CommentVisibility,
    TicketPriority,
    TicketStatus,
)
from app.models import Comment, Ticket, TicketStatusHistory


def _to_naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _escape_like(keyword: str) -> str:
    return keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True, slots=True)
class TicketListFilters:
    """工单分页、筛选与排序条件。"""

    page: int = 1
    page_size: int = 20
    status: str | None = None
    ticket_type: str | None = None
    priority: str | None = None
    assignee_id: int | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    updated_from: datetime | None = None
    updated_to: datetime | None = None
    keyword: str | None = None
    sort_by: Literal["created_at", "updated_at", "priority"] = "updated_at"
    sort_order: Literal["asc", "desc"] = "desc"


class TicketRepository:
    """封装工单、可见范围筛选、稳定排序与评论查询。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active_ticket(self, ticket_id: int) -> Ticket | None:
        """按 ID 读取未软删除工单并预载提交人、处理人与 SLA 快照。"""
        result = await self._session.execute(
            select(Ticket)
            .options(
                selectinload(Ticket.submitted_by),
                selectinload(Ticket.assignee),
                selectinload(Ticket.sla),
            )
            .where(Ticket.id == ticket_id, Ticket.deleted_at.is_(None)),
        )
        return result.scalar_one_or_none()

    def _visibility_condition(
        self,
        *,
        user_id: int,
        role_codes: set[str],
    ) -> ColumnElement[bool]:
        base = Ticket.deleted_at.is_(None)
        if "admin" in role_codes:
            return base
        if "technician" in role_codes:
            return and_(
                base,
                or_(
                    Ticket.submitted_by_id == user_id,
                    Ticket.assignee_id == user_id,
                    and_(
                        Ticket.status == TicketStatus.PENDING_ACCEPTANCE.value,
                        Ticket.assignee_id.is_(None),
                    ),
                ),
            )
        return and_(base, Ticket.submitted_by_id == user_id)

    def _apply_filters(
        self,
        stmt: Select[Ticket],
        filters: TicketListFilters,
        *,
        user_id: int,
        role_codes: set[str],
    ) -> Select[Ticket]:
        conditions: list[ColumnElement[bool]] = [
            self._visibility_condition(user_id=user_id, role_codes=role_codes),
        ]
        if filters.status is not None:
            conditions.append(Ticket.status == filters.status)
        if filters.ticket_type is not None:
            conditions.append(Ticket.ticket_type == filters.ticket_type)
        if filters.priority is not None:
            conditions.append(Ticket.priority == filters.priority)
        if filters.assignee_id is not None:
            conditions.append(Ticket.assignee_id == filters.assignee_id)

        created_from = _to_naive_utc(filters.created_from)
        created_to = _to_naive_utc(filters.created_to)
        updated_from = _to_naive_utc(filters.updated_from)
        updated_to = _to_naive_utc(filters.updated_to)

        if created_from is not None:
            conditions.append(Ticket.created_at >= created_from)
        if created_to is not None:
            conditions.append(Ticket.created_at <= created_to)
        if updated_from is not None:
            conditions.append(Ticket.updated_at >= updated_from)
        if updated_to is not None:
            conditions.append(Ticket.updated_at <= updated_to)

        if filters.keyword is not None:
            pattern = f"%{_escape_like(filters.keyword)}%"
            conditions.append(
                or_(
                    Ticket.title.like(pattern, escape="\\"),
                    Ticket.description.like(pattern, escape="\\"),
                ),
            )

        return stmt.where(*conditions)

    async def list_visible_tickets(
        self,
        filters: TicketListFilters,
        *,
        user_id: int,
        role_codes: set[str],
    ) -> tuple[list[Ticket], int]:
        """按角色可见范围查询分页工单，并强制追加 ID 第二排序键。"""
        filtered = self._apply_filters(
            select(Ticket),
            filters,
            user_id=user_id,
            role_codes=role_codes,
        )
        total = await self._session.scalar(
            select(func.count()).select_from(filtered.subquery()),
        )

        priority_rank = case(
            (
                Ticket.priority == TicketPriority.URGENT.value,
                PRIORITY_ORDER_RANK[TicketPriority.URGENT.value],
            ),
            (
                Ticket.priority == TicketPriority.HIGH.value,
                PRIORITY_ORDER_RANK[TicketPriority.HIGH.value],
            ),
            (
                Ticket.priority == TicketPriority.MEDIUM.value,
                PRIORITY_ORDER_RANK[TicketPriority.MEDIUM.value],
            ),
            else_=PRIORITY_ORDER_RANK[TicketPriority.LOW.value],
        )
        order_clauses: tuple[UnaryExpression[Any], UnaryExpression[int]]
        if filters.sort_order == "asc":
            if filters.sort_by == "priority":
                order_clauses = (priority_rank.asc(), Ticket.id.asc())
            elif filters.sort_by == "created_at":
                order_clauses = (Ticket.created_at.asc(), Ticket.id.asc())
            else:
                order_clauses = (Ticket.updated_at.asc(), Ticket.id.asc())
        else:
            if filters.sort_by == "priority":
                order_clauses = (priority_rank.desc(), Ticket.id.desc())
            elif filters.sort_by == "created_at":
                order_clauses = (Ticket.created_at.desc(), Ticket.id.desc())
            else:
                order_clauses = (Ticket.updated_at.desc(), Ticket.id.desc())

        scalars = await self._session.scalars(
            filtered.options(
                selectinload(Ticket.submitted_by),
                selectinload(Ticket.assignee),
            )
            .order_by(*order_clauses)
            .offset((filters.page - 1) * filters.page_size)
            .limit(filters.page_size),
        )
        return list(scalars.all()), int(total or 0)

    async def list_comments(
        self,
        ticket_id: int,
        *,
        include_internal: bool,
        page: int,
        page_size: int,
    ) -> tuple[list[Comment], int]:
        """在 SQL 层过滤内部备注并按时间稳定分页。"""
        conditions: list[ColumnElement[bool]] = [Comment.ticket_id == ticket_id]
        if not include_internal:
            conditions.append(Comment.visibility == CommentVisibility.PUBLIC.value)

        total = await self._session.scalar(
            select(func.count()).select_from(Comment).where(*conditions),
        )
        comments = await self._session.scalars(
            select(Comment)
            .options(selectinload(Comment.author))
            .where(*conditions)
            .order_by(Comment.created_at.asc(), Comment.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size),
        )
        return list(comments.all()), int(total or 0)

    async def get_comment(self, comment_id: int) -> Comment | None:
        """按 ID 查询单条评论并预载作者。"""
        result = await self._session.execute(
            select(Comment).options(selectinload(Comment.author)).where(Comment.id == comment_id),
        )
        return result.scalar_one_or_none()

    async def list_pool_tickets(
        self,
        filters: TicketListFilters,
    ) -> tuple[list[Ticket], int]:
        """查询未软删除、待受理且无处理人的待领取池工单。"""
        pool_filters = TicketListFilters(
            page=filters.page,
            page_size=filters.page_size,
            status=TicketStatus.PENDING_ACCEPTANCE.value,
            ticket_type=filters.ticket_type,
            priority=filters.priority,
            assignee_id=None,
            created_from=filters.created_from,
            created_to=filters.created_to,
            updated_from=filters.updated_from,
            updated_to=filters.updated_to,
            keyword=filters.keyword,
            sort_by=filters.sort_by,
            sort_order=filters.sort_order,
        )
        filtered = self._apply_filters(
            select(Ticket).where(Ticket.assignee_id.is_(None)),
            pool_filters,
            user_id=0,
            role_codes={"admin"},
        )
        total = await self._session.scalar(
            select(func.count()).select_from(filtered.subquery()),
        )
        priority_rank = case(
            (
                Ticket.priority == TicketPriority.URGENT.value,
                PRIORITY_ORDER_RANK[TicketPriority.URGENT.value],
            ),
            (
                Ticket.priority == TicketPriority.HIGH.value,
                PRIORITY_ORDER_RANK[TicketPriority.HIGH.value],
            ),
            (
                Ticket.priority == TicketPriority.MEDIUM.value,
                PRIORITY_ORDER_RANK[TicketPriority.MEDIUM.value],
            ),
            else_=PRIORITY_ORDER_RANK[TicketPriority.LOW.value],
        )
        order_clauses: tuple[UnaryExpression[Any], UnaryExpression[int]]
        if filters.sort_order == "asc":
            if filters.sort_by == "priority":
                order_clauses = (priority_rank.asc(), Ticket.id.asc())
            elif filters.sort_by == "created_at":
                order_clauses = (Ticket.created_at.asc(), Ticket.id.asc())
            else:
                order_clauses = (Ticket.updated_at.asc(), Ticket.id.asc())
        else:
            if filters.sort_by == "priority":
                order_clauses = (priority_rank.desc(), Ticket.id.desc())
            elif filters.sort_by == "created_at":
                order_clauses = (Ticket.created_at.desc(), Ticket.id.desc())
            else:
                order_clauses = (Ticket.updated_at.desc(), Ticket.id.desc())

        scalars = await self._session.scalars(
            filtered.options(
                selectinload(Ticket.submitted_by),
                selectinload(Ticket.assignee),
            )
            .order_by(*order_clauses)
            .offset((filters.page - 1) * filters.page_size)
            .limit(filters.page_size),
        )
        return list(scalars.all()), int(total or 0)

    async def conditional_update_ticket(
        self,
        ticket_id: int,
        *,
        expected_status: str,
        expected_assignee_id: int | None,
        check_assignee: bool,
        values: dict[str, Any],
    ) -> bool:
        """执行 MySQL 原子条件更新；仅当状态及预期处理人完全匹配时才更新 1 行。"""
        conditions: list[ColumnElement[bool]] = [
            Ticket.id == ticket_id,
            Ticket.deleted_at.is_(None),
            Ticket.status == expected_status,
        ]
        if check_assignee:
            if expected_assignee_id is None:
                conditions.append(Ticket.assignee_id.is_(None))
            else:
                conditions.append(Ticket.assignee_id == expected_assignee_id)

        result = await self._session.execute(
            update(Ticket)
            .where(*conditions)
            .values(**values)
            .execution_options(synchronize_session=False),
        )
        return int(getattr(result, "rowcount", 0) or 0) == 1

    async def list_status_history(
        self,
        ticket_id: int,
        *,
        page: int,
        page_size: int,
    ) -> tuple[list[TicketStatusHistory], int]:
        """按时间正序与 ID 稳定返回工单状态变更历史。"""
        total = await self._session.scalar(
            select(func.count())
            .select_from(TicketStatusHistory)
            .where(TicketStatusHistory.ticket_id == ticket_id),
        )
        entries = await self._session.scalars(
            select(TicketStatusHistory)
            .options(selectinload(TicketStatusHistory.actor))
            .where(TicketStatusHistory.ticket_id == ticket_id)
            .order_by(TicketStatusHistory.created_at.asc(), TicketStatusHistory.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size),
        )
        return list(entries.all()), int(total or 0)
