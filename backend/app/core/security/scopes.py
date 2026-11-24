"""令牌作用域与首次改密访问限制。"""

from app.core.errors import AuthorizationError
from app.core.security.tokens import API_SCOPE, PASSWORD_CHANGE_SCOPE

__all__ = ["API_SCOPE", "PASSWORD_CHANGE_SCOPE", "enforce_user_scope"]


def enforce_user_scope(
    *,
    must_change_password: bool,
    token_scope: str,
    endpoint_scope: str,
) -> None:
    """首次改密期间只允许改密令牌访问改密接口，常态仅允许 API 令牌访问业务接口。"""
    if must_change_password:
        if token_scope != PASSWORD_CHANGE_SCOPE or endpoint_scope != PASSWORD_CHANGE_SCOPE:
            raise AuthorizationError()
        return
    if token_scope != API_SCOPE or endpoint_scope != API_SCOPE:
        raise AuthorizationError()
