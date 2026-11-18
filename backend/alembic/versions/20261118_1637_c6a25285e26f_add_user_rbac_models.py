"""建立用户与 RBAC 模型

Revision ID: c6a25285e26f
Revises: 1a1c0287ed47
Create Date: 2026-11-18 16:37:24.907024

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c6a25285e26f"
down_revision: str | Sequence[str] | None = "1a1c0287ed47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    # Alembic 自动生成的升级操作，已人工检查并补充内置角色。
    op.create_table(
        "roles",
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roles")),
        sa.UniqueConstraint("code", name=op.f("uq_roles_code")),
    )
    op.create_table(
        "users",
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "must_change_password", sa.Boolean(), server_default=sa.text("1"), nullable=False
        ),
        sa.Column("token_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
    )
    op.create_table(
        "user_roles",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"], ["roles.id"], name=op.f("fk_user_roles_role_id_roles"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_roles_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "role_id", name=op.f("pk_user_roles")),
    )
    op.create_index("ix_user_roles_role_id", "user_roles", ["role_id"], unique=False)
    roles = sa.table(
        "roles",
        sa.column("code", sa.String(length=50)),
        sa.column("name", sa.String(length=100)),
        sa.column("description", sa.Text()),
    )
    op.bulk_insert(
        roles,
        [
            {
                "code": "employee",
                "name": "员工",
                "description": "提交并跟踪本人发起的工单",
            },
            {
                "code": "technician",
                "name": "技术人员",
                "description": "受理和处理分配给自己的工单",
            },
            {
                "code": "admin",
                "name": "管理员",
                "description": "管理账号、角色和全部工单",
            },
        ],
    )
    # 升级操作结束。


def downgrade() -> None:
    """回滚。"""
    # 回滚用户、角色和关联表。
    op.execute(
        sa.text(
            "DELETE FROM roles WHERE code IN ('employee', 'technician', 'admin')",
        ),
    )
    op.drop_table("user_roles")
    op.drop_table("users")
    op.drop_table("roles")
    # 回滚操作结束。
