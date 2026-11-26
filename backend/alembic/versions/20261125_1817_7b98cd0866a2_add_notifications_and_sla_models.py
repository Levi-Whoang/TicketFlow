"""建立站内通知、SLA 规则、工单 SLA 快照与 SLA 去重事件表

Revision ID: 7b98cd0866a2
Revises: 56d601eef5a9
Create Date: 2026-11-25 18:17:04.988000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7b98cd0866a2"
down_revision: str | Sequence[str] | None = "56d601eef5a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.create_table(
        "sla_rules",
        sa.Column("ticket_type", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=32), nullable=False),
        sa.Column("response_minutes", sa.Integer(), nullable=False),
        sa.Column("resolution_minutes", sa.Integer(), nullable=False),
        sa.Column("warning_before_minutes", sa.Integer(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sla_rules")),
        sa.UniqueConstraint("ticket_type", "priority", name="uq_sla_rules_type_priority"),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("recipient_id", sa.BigInteger(), nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("notification_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("is_read", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["recipient_id"],
            ["users.id"],
            name=op.f("fk_notifications_recipient_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_notifications_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        "ix_notifications_recipient_read_created",
        "notifications",
        ["recipient_id", "is_read", "created_at"],
        unique=False,
    )
    op.create_table(
        "ticket_sla",
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("sla_rule_id", sa.BigInteger(), nullable=True),
        sa.Column("response_due_at", sa.DateTime(), nullable=False),
        sa.Column("resolution_due_at", sa.DateTime(), nullable=False),
        sa.Column("warning_before_minutes", sa.Integer(), nullable=False),
        sa.Column("first_response_at", sa.DateTime(), nullable=True),
        sa.Column("first_resolved_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["sla_rule_id"],
            ["sla_rules.id"],
            name=op.f("fk_ticket_sla_sla_rule_id_sla_rules"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_ticket_sla_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_sla")),
        sa.UniqueConstraint("ticket_id", name=op.f("uq_ticket_sla_ticket_id")),
    )
    op.create_index(
        "ix_ticket_sla_resolution_due",
        "ticket_sla",
        ["resolution_due_at"],
        unique=False,
    )
    op.create_index(
        "ix_ticket_sla_response_due",
        "ticket_sla",
        ["response_due_at"],
        unique=False,
    )
    op.create_table(
        "sla_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("ticket_sla_id", sa.BigInteger(), nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("sla_type", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("deadline_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_sla_events_ticket_id_tickets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_sla_id"],
            ["ticket_sla.id"],
            name=op.f("fk_sla_events_ticket_sla_id_ticket_sla"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sla_events")),
        sa.UniqueConstraint(
            "ticket_id",
            "sla_type",
            "event_type",
            "deadline_at",
            name="uq_sla_events_dedup",
        ),
    )
    op.create_index("ix_sla_events_ticket_sla_id", "sla_events", ["ticket_sla_id"], unique=False)


def downgrade() -> None:
    """回滚。"""
    op.drop_table("sla_events")
    op.drop_table("ticket_sla")
    op.drop_table("notifications")
    op.drop_table("sla_rules")
