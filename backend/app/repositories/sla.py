"""SLA 规则与工单 SLA 快照异步数据访问仓库（不主动提交业务事务）。"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SlaRule, TicketSla


class SlaRepository:
    """封装 SLA 规则模板与工单快照的异步查询。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_rules(
        self,
        *,
        page: int,
        page_size: int,
    ) -> tuple[list[SlaRule], int]:
        """按类型、优先级和 ID 稳定分页返回全部 SLA 规则。"""
        total = await self._session.scalar(select(func.count()).select_from(SlaRule))
        rows = await self._session.scalars(
            select(SlaRule)
            .order_by(SlaRule.ticket_type.asc(), SlaRule.priority.asc(), SlaRule.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size),
        )
        return list(rows.all()), int(total or 0)

    async def get_rule(self, rule_id: int) -> SlaRule | None:
        return await self._session.get(SlaRule, rule_id)

    async def get_rule_by_type_and_priority(
        self,
        ticket_type: str,
        priority: str,
    ) -> SlaRule | None:
        result = await self._session.execute(
            select(SlaRule).where(
                SlaRule.ticket_type == ticket_type,
                SlaRule.priority == priority,
            ),
        )
        return result.scalar_one_or_none()

    async def get_enabled_rule(
        self,
        ticket_type: str,
        priority: str,
    ) -> SlaRule | None:
        result = await self._session.execute(
            select(SlaRule).where(
                SlaRule.ticket_type == ticket_type,
                SlaRule.priority == priority,
                SlaRule.is_enabled.is_(True),
            ),
        )
        return result.scalar_one_or_none()

    async def get_ticket_sla(self, ticket_id: int) -> TicketSla | None:
        result = await self._session.execute(
            select(TicketSla).where(TicketSla.ticket_id == ticket_id),
        )
        return result.scalar_one_or_none()
