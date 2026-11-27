"""统一异常和错误响应。"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.exceptions import (
    ApiError,
    AuthenticationError,
    AuthorizationError,
    BusinessConflictError,
    ErrorCode,
    RateLimitExceededError,
    ResourceNotFoundError,
)

__all__ = [
    "HTTP_ERROR_CODES",
    "HTTP_ERROR_MESSAGES",
    "ApiError",
    "AuthenticationError",
    "AuthorizationError",
    "BusinessConflictError",
    "ErrorCode",
    "ErrorInfo",
    "ErrorResponse",
    "RateLimitExceededError",
    "ResourceNotFoundError",
    "api_error_handler",
    "build_unhandled_error_response",
    "http_exception_handler",
    "register_exception_handlers",
    "unhandled_exception_handler",
    "validation_error_handler",
]


class ErrorInfo(BaseModel):
    """错误详情。"""

    code: ErrorCode
    message: str
    details: list[dict[str, Any]] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    """统一错误响应。"""

    error: ErrorInfo


HTTP_ERROR_CODES = {
    400: ErrorCode.INVALID_REQUEST,
    401: ErrorCode.AUTHENTICATION_FAILED,
    403: ErrorCode.AUTHORIZATION_DENIED,
    404: ErrorCode.RESOURCE_NOT_FOUND,
    405: ErrorCode.INVALID_REQUEST,
    409: ErrorCode.BUSINESS_CONFLICT,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMIT_EXCEEDED,
    500: ErrorCode.INTERNAL_SERVER_ERROR,
}

HTTP_ERROR_MESSAGES = {
    400: "请求无效",
    401: "认证失败",
    403: "没有访问权限",
    404: "资源不存在",
    405: "请求方法不被允许",
    409: "业务冲突",
    422: "请求参数校验失败",
    429: "请求过于频繁，请稍后重试",
    500: "服务器内部错误",
}


def _error_response(
    status_code: int,
    code: ErrorCode,
    message: str,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorInfo(
            code=code,
            message=message,
            details=details or [],
        ),
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )


def api_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """处理业务异常。"""
    if not isinstance(exc, ApiError):
        raise exc
    headers = dict(exc.headers)
    if exc.status_code == 401 and "WWW-Authenticate" not in headers:
        headers["WWW-Authenticate"] = "Bearer"
    return _error_response(
        exc.status_code,
        exc.code,
        exc.message,
        exc.details,
        headers or None,
    )


def validation_error_handler(
    _request: Request,
    exc: Exception,
) -> JSONResponse:
    """处理参数校验异常。"""
    if not isinstance(exc, RequestValidationError):
        raise exc
    details = [
        {
            "field": ".".join(str(part) for part in item["loc"]),
            "message": item["msg"],
            "type": item["type"],
        }
        for item in exc.errors()
    ]
    return _error_response(
        422,
        ErrorCode.VALIDATION_ERROR,
        "请求参数校验失败",
        details,
    )


def http_exception_handler(
    _request: Request,
    exc: Exception,
) -> JSONResponse:
    """处理标准 HTTP 异常，保留必要响应头且不透出原始内部详情。"""
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    default_message = "服务器内部错误" if exc.status_code >= 500 else "请求无法处理"
    message = HTTP_ERROR_MESSAGES.get(exc.status_code, default_message)
    default_code = (
        ErrorCode.INTERNAL_SERVER_ERROR if exc.status_code >= 500 else ErrorCode.INVALID_REQUEST
    )
    code = HTTP_ERROR_CODES.get(exc.status_code, default_code)
    headers = dict(exc.headers) if exc.headers else {}
    if exc.status_code == 401 and "WWW-Authenticate" not in headers:
        headers["WWW-Authenticate"] = "Bearer"
    return _error_response(exc.status_code, code, message, headers=headers or None)


def build_unhandled_error_response() -> JSONResponse:
    """构造统一的 500 内部错误响应，绝不泄露敏感信息。"""
    return _error_response(
        500,
        ErrorCode.INTERNAL_SERVER_ERROR,
        "服务器内部错误",
    )


def unhandled_exception_handler(
    _request: Request,
    _exc: Exception,
) -> JSONResponse:
    """兜底处理未捕获异常，绝不向客户端泄露 SQL、密钥、配置或堆栈。"""
    return build_unhandled_error_response()


def register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常处理器。"""
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
