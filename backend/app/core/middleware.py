"""中间件注册。"""

from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.errors import build_unhandled_error_response
from app.core.logging import REQUEST_ID_HEADER, request_id_var, request_logger

DEFAULT_CORS_ORIGINS: list[str] = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


class RequestContextMiddleware(BaseHTTPMiddleware):
    """生成请求 ID、绑定上下文追踪变量、捕获未处理异常并记录访问日志。"""

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        request_id = str(uuid4())
        request.state.request_id = request_id
        started_at = perf_counter()
        token = request_id_var.set(request_id)

        try:
            try:
                response = await call_next(request)
            except Exception:
                request_logger.exception(
                    "request_failed",
                    extra={
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status_code": 500,
                        "duration_ms": round((perf_counter() - started_at) * 1000, 2),
                    },
                )
                response = build_unhandled_error_response()
                response.headers[REQUEST_ID_HEADER] = request_id
                return response

            response.headers[REQUEST_ID_HEADER] = request_id
            _log_request(request_id, request, response.status_code, started_at)
            return response
        finally:
            request_id_var.reset(token)


def _log_request(
    request_id: str,
    request: Request,
    status_code: int,
    started_at: float,
) -> None:
    log_extra = {
        "request_id": request_id,
        "method": request.method,
        "path": request.url.path,
        "status_code": status_code,
        "duration_ms": round((perf_counter() - started_at) * 1000, 2),
    }
    if status_code >= 500:
        request_logger.error("request_completed", extra=log_extra)
    else:
        request_logger.info("request_completed", extra=log_extra)


def register_middleware(
    app: FastAPI,
    *,
    cors_origins: list[str] | None = None,
) -> None:
    """挂载应用中间件（CORSMiddleware 位于最外层以确保预检与错误响应均带 CORS 头）。"""
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins if cors_origins is not None else DEFAULT_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Idempotency-Key"],
        expose_headers=[
            REQUEST_ID_HEADER,
            "Idempotency-Replayed",
            "Retry-After",
            "X-Cache",
        ],
    )
