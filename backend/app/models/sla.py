"""SLA 规则模板、工单 SLA 快照与数据库去重 SLA 事件 ORM 模型。"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BaseModel
from app.models.ticket import Ticket


class SlaRule(BaseModel):
    """按工单类型与优先级配置的 SLA 时限规则模板。"""

    __tablename__ = "sla_rules"
    __table_args__ = (
        UniqueConstraint(
            "ticket_type",
            "priority",
            name="uq_sla_rules_type_priority",
        ),
    )

    ticket_type: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[str] = mapped_column(String(32), nullable=False)
    response_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    warning_before_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )


class TicketSla(BaseModel):
    """建单时固化的工单级 SLA 快照，不随规则模板后续修改而回溯变更。"""

    __tablename__ = "ticket_sla"
    __table_args__ = (
        Index("ix_ticket_sla_response_due", "response_due_at"),
        Index("ix_ticket_sla_resolution_due", "resolution_due_at"),
    )

    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    sla_rule_id: Mapped[int | None] = mapped_column(
        ForeignKey("sla_rules.id", ondelete="SET NULL"),
        nullable=True,
    )
    response_due_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    resolution_due_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    warning_before_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    ticket: Mapped[Ticket] = relationship(back_populates="sla")
    sla_rule: Mapped[SlaRule | None] = relationship()


class SlaEvent(Base):
    """SLA 预警与超时事件，通过四列唯一键在数据库层保证并发扫描严格去重。"""

    __tablename__ = "sla_events"
    __table_args__ = (
        UniqueConstraint(
            "ticket_id",
            "sla_type",
            "event_type",
            "deadline_at",
            name="uq_sla_events_dedup",
        ),
        Index("ix_sla_events_ticket_sla_id", "ticket_sla_id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    ticket_sla_id: Mapped[int] = mapped_column(
        ForeignKey("ticket_sla.id", ondelete="CASCADE"),
        nullable=False,
    )
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    sla_type: Mapped[str] = mapped_column(String(32), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    ticket_sla: Mapped[TicketSla] = relationship()
    ticket: Mapped[Ticket] = relationship()
