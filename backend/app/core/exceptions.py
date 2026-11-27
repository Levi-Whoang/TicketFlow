"""无 Web 框架依赖的通用业务错误码与异常定义（可供 domain 与 core 共用）。"""

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    """标准错误码。"""

    INVALID_REQUEST = "INVALID_REQUEST"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    AUTHORIZATION_DENIED = "AUTHORIZATION_DENIED"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    BUSINESS_CONFLICT = "BUSINESS_CONFLICT"
    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"
    INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"


class ApiError(Exception):
    """业务异常基类。"""

    def __init__(
        self,
        message: str = "请求无效",
        *,
        code: ErrorCode = ErrorCode.INVALID_REQUEST,
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or []
        self.headers = headers or {}


class AuthenticationError(ApiError):
    """认证失败。"""

    def __init__(self, message: str = "认证失败") -> None:
        super().__init__(
            message,
            code=ErrorCode.AUTHENTICATION_FAILED,
            status_code=401,
        )


class AuthorizationError(ApiError):
    """权限不足。"""

    def __init__(self, message: str = "没有访问权限") -> None:
        super().__init__(
            message,
            code=ErrorCode.AUTHORIZATION_DENIED,
            status_code=403,
        )


class ResourceNotFoundError(ApiError):
    """资源不存在。"""

    def __init__(self, message: str = "资源不存在") -> None:
        super().__init__(
            message,
            code=ErrorCode.RESOURCE_NOT_FOUND,
            status_code=404,
        )


class BusinessConflictError(ApiError):
    """业务状态冲突。"""

    def __init__(self, message: str = "业务冲突") -> None:
        super().__init__(
            message,
            code=ErrorCode.BUSINESS_CONFLICT,
            status_code=409,
        )


class RateLimitExceededError(ApiError):
    """请求频率超过限流阈值。"""

    def __init__(
        self,
        *,
        retry_after: int,
        message: str = "请求过于频繁，请稍后重试",
    ) -> None:
        safe_retry = max(1, int(retry_after))
        super().__init__(
            message,
            code=ErrorCode.RATE_LIMIT_EXCEEDED,
            status_code=429,
            details=[{"retry_after_seconds": safe_retry}],
            headers={"Retry-After": str(safe_retry)},
        )
