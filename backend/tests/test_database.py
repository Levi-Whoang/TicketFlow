from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import Annotated, Self, cast

import httpx
import pytest
from fastapi import Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.api.deps.database import get_async_session
from app.config import PROJECT_ROOT, Settings, load_settings
from app.infrastructure.database import AsyncDatabase
from app.infrastructure.sync_database import SyncDatabase
from app.main import create_app


class FakeSession:
    """模拟请求级 Session。"""

    def __init__(self) -> None:
        self.closed = False
        self.rolled_back = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc: object,
        traceback: object,
    ) -> None:
        self.closed = True

    async def rollback(self) -> None:
        self.rolled_back = True


class FakeSessionFactory:
    """返回模拟 Session。"""

    def __init__(self) -> None:
        self.session = FakeSession()

    def __call__(self) -> FakeSession:
        return self.session


def _request(factory: object | None = None) -> Request:
    state = SimpleNamespace()
    if factory is not None:
        state.async_session_factory = factory
    app = SimpleNamespace(state=state)
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
            "app": app,
        },
    )


async def test_session_dependency_closes_on_success() -> None:
    """请求成功后关闭 Session。"""
    factory = FakeSessionFactory()
    dependency = cast(
        AsyncGenerator[AsyncSession, None],
        get_async_session(_request(factory)),
    )

    session = cast(FakeSession, await anext(dependency))
    await dependency.aclose()

    assert session is factory.session
    assert factory.session.closed is True
    assert factory.session.rolled_back is False


async def test_session_dependency_rolls_back_on_error() -> None:
    """请求异常时回滚并关闭 Session。"""
    factory = FakeSessionFactory()
    dependency = cast(
        AsyncGenerator[AsyncSession, None],
        get_async_session(_request(factory)),
    )
    await anext(dependency)

    with pytest.raises(RuntimeError, match="boom"):
        await dependency.athrow(RuntimeError("boom"))

    assert factory.session.closed is True
    assert factory.session.rolled_back is True


async def test_session_dependency_requires_initialization() -> None:
    """未初始化时拒绝创建 Session。"""
    dependency = get_async_session(_request())

    with pytest.raises(RuntimeError, match="异步数据库尚未初始化"):
        await anext(dependency)


async def test_async_database_creates_session_and_disposes() -> None:
    """异步数据库设施创建 Session 工厂并可释放。"""
    settings = load_settings(PROJECT_ROOT / ".env.example")
    database = AsyncDatabase.create(
        settings.database_url.get_secret_value(),
    )

    async with database.session_factory() as session:
        assert isinstance(session, AsyncSession)
        assert session.bind is database.engine

    await database.dispose()


async def test_sync_and_async_database_are_independent() -> None:
    """异步与同步数据库设施不共享 Engine 或 Session。"""
    settings = load_settings(PROJECT_ROOT / ".env.example")
    async_database = AsyncDatabase.create(
        settings.database_url.get_secret_value(),
    )
    sync_database = SyncDatabase.create(
        settings.sync_database_url.get_secret_value(),
    )

    try:
        assert id(async_database.engine) != id(sync_database.engine)
        assert async_database.engine.url.drivername == "mysql+asyncmy"
        assert sync_database.engine.url.drivername == "mysql+pymysql"

        async with async_database.session_factory() as async_session:
            assert isinstance(async_session, AsyncSession)

        with sync_database.session_factory() as sync_session:
            assert isinstance(sync_session, Session)
            assert sync_session.bind is sync_database.engine
    finally:
        await async_database.dispose()
        sync_database.dispose()


def test_real_sync_mysql_session(sync_mysql_session: Session) -> None:
    """同步 Session 可连接真实 MySQL。"""
    result = sync_mysql_session.execute(text("SELECT 1"))
    assert result.scalar_one() == 1


async def test_real_mysql_session_dependency(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    """真实请求可通过依赖执行 MySQL 查询。"""
    timezone_result = await async_mysql_session.execute(
        text("SELECT @@session.time_zone"),
    )
    assert timezone_result.scalar_one() == "+00:00"

    test_settings = mysql_test_settings.model_copy(
        update={
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    application = create_app(test_settings)

    async def probe(
        session: Annotated[AsyncSession, Depends(get_async_session)],
    ) -> dict[str, int]:
        result = await session.execute(text("SELECT 1"))
        timezone = await session.execute(text("SELECT @@session.time_zone"))
        assert timezone.scalar_one() == "+00:00"
        return {"value": result.scalar_one()}

    application.add_api_route("/db-probe", probe)

    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            response = await client.get("/db-probe")

    assert response.status_code == 200
    assert response.json() == {"value": 1}
