"""认证接口的请求与响应模型。"""

from pydantic import BaseModel, Field, SecretStr


class InitialPasswordChangeRequest(BaseModel):
    """首次改密请求。"""

    new_password: SecretStr = Field(min_length=12, max_length=128)


class InitialPasswordChangeResponse(BaseModel):
    """首次改密响应。"""

    must_change_password: bool = False
    relogin_required: bool = True
