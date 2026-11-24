"""补充工单首次公开响应与首次解决时间戳字段

Revision ID: e2afb2686610
Revises: 2782504ac3b2
Create Date: 2026-11-24 20:40:00.300799

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e2afb2686610"
down_revision: str | Sequence[str] | None = "2782504ac3b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.add_column("tickets", sa.Column("first_response_at", sa.DateTime(), nullable=True))
    op.add_column("tickets", sa.Column("first_resolved_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """回滚。"""
    op.drop_column("tickets", "first_resolved_at")
    op.drop_column("tickets", "first_response_at")
