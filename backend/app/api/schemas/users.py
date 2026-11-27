"""管理员账号接口的请求与响应模型。"""

import re
from datetime import UTC, datetime
from math import ceil
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_serializer,
    field_validator,
)

from app.models import User

_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")


def _validate_non_blank_secret(value: SecretStr) -> SecretStr:
    if not value.get_secret_value().strip():
        raise ValueError("密码不能全为空白字符")
    return value


class UserCreateRequest(BaseModel):
    """创建员工或技术人员账号的请求。"""

    username: str = Field(min_length=3, max_length=50)
    email: EmailStr = Field(max_length=254)
    initial_password: SecretStr = Field(min_length=12, max_length=128)
    role_code: Literal["employee", "technician"]

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        normalized = value.strip()
        if not _USERNAME_PATTERN.fullmatch(normalized):
            raise ValueError(
                "用户名仅允许 3–50 位字母、数字、点、下划线或连字符，且不能包含 @ 或空白"
            )
        return normalized

    @field_validator("initial_password")
    @classmethod
    def validate_initial_password(cls, value: SecretStr) -> SecretStr:
        return _validate_non_blank_secret(value)


class UserStatusUpdateRequest(BaseModel):
    """管理员启用或停用账号的请求。"""

    is_active: bool


class UserRoleUpdateRequest(BaseModel):
    """设置账号角色集合的请求。"""

    roles: list[Literal["employee", "technician", "admin"]]


class PasswordResetRequest(BaseModel):
    """管理员重置密码的请求。"""

    temporary_password: SecretStr = Field(min_length=12, max_length=128)

    @field_validator("temporary_password")
    @classmethod
    def validate_temporary_password(cls, value: SecretStr) -> SecretStr:
        return _validate_non_blank_secret(value)


class PasswordResetResponse(BaseModel):
    """管理员重置密码的响应。"""

    must_change_password: bool = True
    relogin_required: bool = True


class UserResponse(BaseModel):
    """不包含密码哈希的账号响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    roles: list[str]
    is_active: bool
    must_change_password: bool
    created_at: datetime
    last_login_at: datetime | None

    @classmethod
    def from_user(cls, user: User) -> "UserResponse":
        """将 ORM 用户和预载角色转换为安全响应。"""
        return cls(
            id=user.id,
            username=user.username,
            email=user.email,
            roles=sorted({link.role.code for link in user.user_roles}),
            is_active=user.is_active,
            must_change_password=user.must_change_password,
            created_at=user.created_at,
            last_login_at=user.last_login_at,
        )

    @field_serializer("created_at", "last_login_at")
    def serialize_utc_datetime(self, value: datetime | None) -> str | None:
        """按 UTC RFC 3339 格式输出数据库时间。"""
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        else:
            value = value.astimezone(UTC)
        return value.isoformat().replace("+00:00", "Z")


class PaginationResponse(BaseModel):
    """分页元数据。"""

    page: int
    page_size: int
    total: int
    pages: int

    @classmethod
    def create(cls, page: int, page_size: int, total: int) -> "PaginationResponse":
        """根据记录总数计算总页数。"""
        return cls(
            page=page,
            page_size=page_size,
            total=total,
            pages=ceil(total / page_size) if total else 0,
        )


class UserListResponse(BaseModel):
    """账号列表与分页元数据。"""

    items: list[UserResponse]
    pagination: PaginationResponse
