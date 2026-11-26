"""后端应用的标准导入入口。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.router import api_router
from app.config import Settings, SettingsError, load_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import DEFAULT_CORS_ORIGINS, register_middleware
from app.infrastructure.database import AsyncDatabase
from app.infrastructure.redis_client import AsyncRedisClient

APP_NAME = "TicketFlow"


def _resolve_initial_cors_origins(settings: Settings | None) -> list[str]:
    if settings is not None:
        return list(settings.cors_origins)
    try:
        return list(load_settings().cors_origins)
    except SettingsError:
        return list(DEFAULT_CORS_ORIGINS)


def create_app(settings: Settings | None = None) -> FastAPI:
    """创建 FastAPI 应用。"""
    configure_logging(settings.log_level if settings else "INFO")
    cors_origins = _resolve_initial_cors_origins(settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime_settings = settings or load_settings()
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
            await redis_client.close()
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
    application.include_router(api_router)
    return application


app = create_app()

__all__ = ["APP_NAME", "app", "create_app"]
