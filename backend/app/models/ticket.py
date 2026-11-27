"""工单、状态历史、评论与审计日志 ORM 模型。"""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.tickets import CommentVisibility, TicketPriority, TicketStatus
from app.models.base import Base, BaseModel
from app.models.user import User

if TYPE_CHECKING:
    from app.models.sla import TicketSla


class Ticket(BaseModel):
    """工单主记录。"""

    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_status_updated_at", "status", "updated_at"),
        Index(
            "ix_tickets_submitted_deleted_created",
            "submitted_by_id",
            "deleted_at",
            "created_at",
        ),
        Index(
            "ix_tickets_submitted_deleted_updated",
            "submitted_by_id",
            "deleted_at",
            "updated_at",
        ),
        Index(
            "ix_tickets_deleted_updated_id",
            "deleted_at",
            "updated_at",
            "id",
        ),
        Index(
            "ix_tickets_deleted_status_updated",
            "deleted_at",
            "status",
            "updated_at",
        ),
        Index(
            "ix_tickets_deleted_type_status_created",
            "deleted_at",
            "ticket_type",
            "status",
            "created_at",
        ),
        Index(
            "ix_tickets_assignee_deleted_updated_id",
            "assignee_id",
            "deleted_at",
            "updated_at",
            "id",
        ),
        Index(
            "ix_tickets_assignee_status_updated",
            "assignee_id",
            "status",
            "updated_at",
        ),
        Index("ix_tickets_type_priority", "ticket_type", "priority"),
        Index("ix_tickets_created_at", "created_at"),
        Index("ix_tickets_updated_at", "updated_at"),
    )

    submitted_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assignee_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    ticket_type: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=TicketPriority.MEDIUM.value,
        server_default=text("'medium'"),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=TicketStatus.PENDING_ACCEPTANCE.value,
        server_default=text("'pending_acceptance'"),
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    delete_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    submitted_by: Mapped[User] = relationship(foreign_keys=[submitted_by_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    deleted_by: Mapped[User | None] = relationship(foreign_keys=[deleted_by_id])
    status_history: Mapped[list["TicketStatusHistory"]] = relationship(
        back_populates="ticket",
        order_by="TicketStatusHistory.id",
    )
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="ticket",
        order_by="Comment.id",
    )
    sla: Mapped["TicketSla | None"] = relationship(
        back_populates="ticket",
        uselist=False,
    )


class TicketStatusHistory(Base):
    """工单每次状态变化的不可变历史记录。"""

    __tablename__ = "ticket_status_history"
    __table_args__ = (Index("ix_ticket_status_history_ticket_created", "ticket_id", "created_at"),)

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    ticket: Mapped[Ticket] = relationship(back_populates="status_history")
    actor: Mapped[User] = relationship()


class Comment(BaseModel):
    """工单员工可见回复与内部处理备注。"""

    __tablename__ = "comments"
    __table_args__ = (
        Index("ix_comments_ticket_visibility_created", "ticket_id", "visibility", "created_at"),
    )

    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    visibility: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=CommentVisibility.PUBLIC.value,
        server_default=text("'public'"),
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)

    ticket: Mapped[Ticket] = relationship(back_populates="comments")
    author: Mapped[User] = relationship()


class AuditLog(Base):
    """关键业务操作的只追加持久审计日志。"""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_ticket_created", "ticket_id", "created_at"),
        Index("ix_audit_logs_actor_created", "actor_id", "created_at"),
        Index("ix_audit_logs_action_created", "action", "created_at"),
        Index("ix_audit_logs_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    ticket_id: Mapped[int | None] = mapped_column(
        ForeignKey("tickets.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )

    actor: Mapped[User | None] = relationship()
    ticket: Mapped[Ticket | None] = relationship()
