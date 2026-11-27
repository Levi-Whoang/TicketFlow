"""Celery 同步数据库设施。"""

from dataclasses import dataclass
from threading import Lock
from typing import Self

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.infrastructure.mysql_timezone import set_mysql_session_timezone

_SHARED_POOL_LOCK = Lock()
_SHARED_SYNC_DATABASES: dict[str, "SyncDatabase"] = {}


def get_shared_sync_database(url: str) -> "SyncDatabase":
    """在 Celery Worker 进程内复用同步数据库连接池，避免周期任务每次重建销毁引擎。"""
    with _SHARED_POOL_LOCK:
        db = _SHARED_SYNC_DATABASES.get(url)
        if db is None:
            db = SyncDatabase.create(url)
            _SHARED_SYNC_DATABASES[url] = db
        return db


@dataclass(slots=True)
class SyncDatabase:
    """持有独立同步 Engine 和 Session 工厂。"""

    engine: Engine
    session_factory: sessionmaker[Session]

    @classmethod
    def create(cls, url: str) -> Self:
        """创建同步数据库设施。"""
        engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
        event.listen(engine, "connect", set_mysql_session_timezone)
        session_factory = sessionmaker(
            bind=engine,
            class_=Session,
            expire_on_commit=False,
            autoflush=False,
        )
        return cls(engine=engine, session_factory=session_factory)

    def dispose(self) -> None:
        """释放连接池。"""
        self.engine.dispose()
