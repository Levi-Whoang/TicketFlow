"""add statistics and audit query indexes

Revision ID: 9c4d7a1e2f80
Revises: 7b98cd0866a2
Create Date: 2026-11-26 19:45:00.000000+00:00

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c4d7a1e2f80"
down_revision: str | Sequence[str] | None = "7b98cd0866a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """为工单列表、统计聚合与只读审计分页补齐复合索引。"""
    op.create_index(
        "ix_tickets_submitted_deleted_updated",
        "tickets",
        ["submitted_by_id", "deleted_at", "updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_tickets_deleted_status_updated",
        "tickets",
        ["deleted_at", "status", "updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_tickets_deleted_created_type_status",
        "tickets",
        ["deleted_at", "created_at", "ticket_type", "status"],
        unique=False,
    )
    op.create_index(
        "ix_audit_logs_created_id",
        "audit_logs",
        ["created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    """回滚阶段 H 新增的复合索引。"""
    op.drop_index("ix_audit_logs_created_id", table_name="audit_logs")
    op.drop_index("ix_tickets_deleted_created_type_status", table_name="tickets")
    op.drop_index("ix_tickets_deleted_status_updated", table_name="tickets")
    op.drop_index("ix_tickets_submitted_deleted_updated", table_name="tickets")
