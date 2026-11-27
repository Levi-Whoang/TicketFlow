"""用户数据查询仓库。"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Role, User, UserRole


class UserRepository:
    """封装用户列表、详情、悲观锁和登录标识查询。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_users(self, page: int, page_size: int) -> tuple[list[User], int]:
        """按创建时间和 ID 稳定排序，返回单页用户及总数。"""
        total = await self._session.scalar(select(func.count(User.id)))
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

    async def get_user_for_update(self, user_id: int) -> User | None:
        """加排他行锁查询目标用户并预载角色关联。"""
        result = await self._session.execute(
            select(User)
            .options(selectinload(User.user_roles).selectinload(UserRole.role))
            .where(User.id == user_id)
            .with_for_update(),
        )
        return result.scalar_one_or_none()

    async def lock_active_admin_ids(self) -> list[int]:
        """按固定 ID 顺序加行锁读取全部活跃管理员 ID，防止并发互相停用/降权锁死系统。"""
        result = await self._session.scalars(
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(User.is_active.is_(True), Role.code == "admin")
            .order_by(User.id.asc())
            .with_for_update(),
        )
        return list(result.all())

    async def get_by_identifier(self, identifier: str) -> User | None:
        """按邮箱（含 @）或用户名精确查询用户，避免用户名与邮箱撞名引发多行异常。"""
        normalized = identifier.strip()
        condition = User.email == normalized if "@" in normalized else User.username == normalized
        result = await self._session.execute(
            select(User)
            .options(selectinload(User.user_roles).selectinload(UserRole.role))
            .where(condition),
        )
        return result.scalar_one_or_none()
