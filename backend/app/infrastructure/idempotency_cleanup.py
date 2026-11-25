"""过期幂等记录清理服务与同步 CLI 命令（供运维命令及后续 Celery Beat 复用）。"""

from datetime import UTC, datetime

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import Settings, load_settings
from app.infrastructure.sync_database import SyncDatabase
from app.models import IdempotencyRecord


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def purge_expired_idempotency_records(
    session: Session,
    *,
    now: datetime | None = None,
) -> int:
    """在同步事务中删除已过期的幂等记录，保留未过期记录，可安全重复执行。"""
    cutoff = now if now is not None else _utc_now_naive()
    if cutoff.tzinfo is not None:
        cutoff = cutoff.astimezone(UTC).replace(tzinfo=None)
    result = session.execute(
        delete(IdempotencyRecord).where(IdempotencyRecord.expires_at <= cutoff),
    )
    deleted = int(getattr(result, "rowcount", 0) or 0)
    session.commit()
    return deleted


def run_idempotency_cleanup(
    settings: Settings | None = None,
    *,
    now: datetime | None = None,
) -> int:
    """使用独立短生命周期同步数据库连接清理过期幂等记录。"""
    runtime_settings = settings or load_settings()
    database = SyncDatabase.create(
        runtime_settings.sync_database_url.get_secret_value(),
    )
    try:
        with database.session_factory() as session:
            return purge_expired_idempotency_records(session, now=now)
    finally:
        database.dispose()


if __name__ == "__main__":
    deleted_count = run_idempotency_cleanup()
    print(f"Purged expired idempotency records: {deleted_count}")
