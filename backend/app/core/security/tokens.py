"""JWT 访问令牌与首次改密令牌签发与校验。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt

from app.config import Settings
from app.core.errors import AuthenticationError

TOKEN_ISSUER = "TicketFlow"
TOKEN_AUDIENCE = "ticketflow-api"
API_SCOPE = "api"
PASSWORD_CHANGE_SCOPE = "password_change"


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    """访问令牌中可信的用户标识、版本和作用域。"""

    user_id: int
    token_version: int
    scope: str


def create_access_token(
    user_id: int,
    token_version: int,
    settings: Settings,
    *,
    scope: str,
    expires_delta: timedelta | None = None,
) -> str:
    """签发带指定作用域的短期令牌。"""
    if scope not in {API_SCOPE, PASSWORD_CHANGE_SCOPE}:
        raise ValueError("不支持的令牌作用域")
    now = datetime.now(UTC)
    lifetime = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.access_token_expire_minutes)
    )
    payload = {
        "sub": str(user_id),
        "ver": token_version,
        "scope": scope,
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
        "iat": now,
        "exp": now + lifetime,
        "jti": uuid4().hex,
    }
    return jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def create_password_change_token(
    user_id: int,
    token_version: int,
    settings: Settings,
) -> str:
    """签发只能用于首次改密的短期令牌。"""
    return create_access_token(
        user_id,
        token_version,
        settings,
        scope=PASSWORD_CHANGE_SCOPE,
    )


def decode_access_token(
    token: str,
    settings: Settings,
) -> AccessTokenClaims:
    """校验令牌签名、受众、签发方、过期时间和通用声明。"""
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
        scope = payload["scope"]
        jti = payload["jti"]
        if (
            not isinstance(scope, str)
            or scope not in {API_SCOPE, PASSWORD_CHANGE_SCOPE}
            or not isinstance(subject, str)
            or not subject.isdecimal()
            or int(subject) <= 0
            or type(version) is not int
            or version < 0
            or not isinstance(jti, str)
            or not jti
        ):
            raise ValueError("令牌声明无效")
        return AccessTokenClaims(
            user_id=int(subject),
            token_version=version,
            scope=scope,
        )
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise AuthenticationError() from None


def decode_password_change_token(
    token: str,
    settings: Settings,
) -> AccessTokenClaims:
    """校验令牌属于首次改密作用域。"""
    claims = decode_access_token(token, settings)
    if claims.scope != PASSWORD_CHANGE_SCOPE:
        raise AuthenticationError()
    return claims
