"""后端应用的标准导入入口。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.router import build_api_router
from app.config import Settings, SettingsError, load_settings, validate_runtime_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import DEFAULT_CORS_ORIGINS, register_middleware
from app.infrastructure.database import AsyncDatabase
from app.infrastructure.redis_client import AsyncRedisClient

APP_NAME = "TicketFlow"


def _resolve_initial_runtime_defaults(
    settings: Settings | None,
) -> tuple[list[str], str]:
    if settings is not None:
        return list(settings.cors_origins), settings.api_prefix
    try:
        loaded = load_settings()
        return list(loaded.cors_origins), loaded.api_prefix
    except SettingsError:
        return list(DEFAULT_CORS_ORIGINS), "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    """创建 FastAPI 应用。"""
    if settings is not None:
        validate_runtime_settings(settings)
    configure_logging(settings.log_level if settings else "INFO")
    cors_origins, api_prefix = _resolve_initial_runtime_defaults(settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime_settings = (
            validate_runtime_settings(settings) if settings is not None else load_settings()
        )
        application.state.settings = runtime_settings
        configure_logging(runtime_settings.log_level)
        database = AsyncDatabase.create(
            runtime_settings.database_url.get_secret_value(),
        )
        redis_client = AsyncRedisClient.create(
            runtime_settings.redis_url.get_secret_value(),
        )
        application.state.async_database = database
        application.state.async_session_factory = database.session_factory
        application.state.redis_client = redis_client
        try:
            yield
        finally:
            try:
                await redis_client.close()
            finally:
                await database.dispose()

    application = FastAPI(
        title=APP_NAME,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    register_middleware(application, cors_origins=cors_origins)
    register_exception_handlers(application)
    application.include_router(build_api_router(api_prefix))
    return application


app = create_app()

__all__ = ["APP_NAME", "app", "create_app"]
