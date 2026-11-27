"""用户角色读取的纯领域辅助函数（不依赖 FastAPI 或 API 层）。"""

from typing import Protocol


class _RoleLike(Protocol):
    code: str


class _UserRoleLike(Protocol):
    role: _RoleLike


class _UserWithRoles(Protocol):
    user_roles: list[_UserRoleLike]


def get_user_role_codes(user: object) -> set[str]:
    """提取用户当前在数据库中生效的角色代码集合。"""
    links = getattr(user, "user_roles", ())
    return {str(link.role.code) for link in links}
