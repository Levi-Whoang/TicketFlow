"""首次改密令牌签发与校验。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt

from app.config import Settings
from app.core.errors import AuthenticationError

TOKEN_ISSUER = "TicketFlow"
TOKEN_AUDIENCE = "ticketflow-api"
PASSWORD_CHANGE_SCOPE = "password_change"


@dataclass(frozen=True, slots=True)
class PasswordChangeClaims:
    """首次改密令牌中可信的用户标识和版本。"""

    user_id: int
    token_version: int


def create_password_change_token(
    user_id: int,
    token_version: int,
    settings: Settings,
) -> str:
    """签发只能用于首次改密的短期令牌。"""
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "ver": token_version,
        "scope": PASSWORD_CHANGE_SCOPE,
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
        "jti": uuid4().hex,
    }
    return jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def decode_password_change_token(
    token: str,
    settings: Settings,
) -> PasswordChangeClaims:
    """校验令牌签名、受众、签发方和首次改密作用域。"""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            audience=TOKEN_AUDIENCE,
            issuer=TOKEN_ISSUER,
            options={"require": ["sub", "ver", "scope", "iat", "exp", "jti"]},
        )
        subject = payload["sub"]
        version = payload["ver"]
        if (
            payload["scope"] != PASSWORD_CHANGE_SCOPE
            or not isinstance(subject, str)
            or not subject.isdecimal()
            or type(version) is not int
            or version < 0
        ):
            raise ValueError("令牌声明无效")
        return PasswordChangeClaims(user_id=int(subject), token_version=version)
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise AuthenticationError() from None
