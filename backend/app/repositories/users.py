"""用户数据查询仓库。"""

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import User, UserRole


class UserRepository:
    """封装用户列表、详情和登录标识查询。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_users(self, page: int, page_size: int) -> tuple[list[User], int]:
        """按创建时间和 ID 稳定排序，返回单页用户及总数。"""
        total = await self._session.scalar(select(func.count()).select_from(User))
        users = await self._session.scalars(
            select(User)
            .options(selectinload(User.user_roles).selectinload(UserRole.role))
            .order_by(User.created_at.desc(), User.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size),
        )
        return list(users.all()), int(total or 0)

    async def get_user(self, user_id: int) -> User | None:
        """按 ID 查询用户并预载角色关联。"""
        result = await self._session.execute(
            select(User)
            .options(selectinload(User.user_roles).selectinload(UserRole.role))
            .where(User.id == user_id),
        )
        return result.scalar_one_or_none()

    async def get_by_identifier(self, identifier: str) -> User | None:
        """按用户名或邮箱查询用户并预载角色关联。"""
        result = await self._session.execute(
            select(User)
            .options(selectinload(User.user_roles).selectinload(UserRole.role))
            .where(or_(User.username == identifier, User.email == identifier)),
        )
        return result.scalar_one_or_none()
