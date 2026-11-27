"""认证接口的请求与响应模型。"""

from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator


class LoginRequest(BaseModel):
    """用户名或邮箱加密码登录请求。"""

    identifier: str = Field(
        min_length=1,
        max_length=254,
        description="用户名或邮箱",
        examples=["admin"],
    )
    password: SecretStr = Field(
        min_length=1,
        max_length=128,
        description="登录密码",
    )

    @field_validator("identifier")
    @classmethod
    def strip_identifier(cls, value: str) -> str:
        """去除首尾空白并拒绝全空白标识。"""
        normalized = value.strip()
        if not normalized:
            raise ValueError("登录标识不能为空")
        return normalized


class LoginResponse(BaseModel):
    """登录成功响应。"""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    must_change_password: bool


class InitialPasswordChangeRequest(BaseModel):
    """首次改密请求。"""

    new_password: SecretStr = Field(min_length=12, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("新密码不能全为空白字符")
        return value


class InitialPasswordChangeResponse(BaseModel):
    """首次改密响应。"""

    must_change_password: bool = False
    relogin_required: bool = True


class PasswordChangeRequest(BaseModel):
    """已登录用户修改密码的请求。"""

    old_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("新密码不能全为空白字符")
        return value
