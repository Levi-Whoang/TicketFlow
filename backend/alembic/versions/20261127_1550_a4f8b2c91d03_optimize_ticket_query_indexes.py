"""optimize ticket query indexes

Revision ID: a4f8b2c91d03
Revises: 9c4d7a1e2f80
Create Date: 2026-11-27 15:50:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4f8b2c91d03"
down_revision: str | Sequence[str] | None = "9c4d7a1e2f80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """补充默认排序与技术员工作台复合索引，并修正等值列在前的统计组合索引顺序。"""
    op.drop_index("ix_tickets_deleted_created_type_status", table_name="tickets")
    op.create_index(
        "ix_tickets_deleted_type_status_created",
        "tickets",
        ["deleted_at", "ticket_type", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_tickets_deleted_updated_id",
        "tickets",
        ["deleted_at", "updated_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_tickets_assignee_deleted_updated_id",
        "tickets",
        ["assignee_id", "deleted_at", "updated_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    """回滚优化索引至前一版本结构。"""
    op.drop_index("ix_tickets_assignee_deleted_updated_id", table_name="tickets")
    op.drop_index("ix_tickets_deleted_updated_id", table_name="tickets")
    op.drop_index("ix_tickets_deleted_type_status_created", table_name="tickets")
    op.create_index(
        "ix_tickets_deleted_created_type_status",
        "tickets",
        ["deleted_at", "created_at", "ticket_type", "status"],
        unique=False,
    )
