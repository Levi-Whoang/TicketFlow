"""过期幂等记录清理服务与同步 CLI 命令（供运维命令及后续 Celery Beat 复用）。"""

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings, load_settings
from app.infrastructure.sync_database import SyncDatabase
from app.models import IdempotencyRecord

_CLEANUP_BATCH_SIZE = 1000


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def purge_expired_idempotency_records(
    session: Session,
    *,
    now: datetime | None = None,
    batch_size: int = _CLEANUP_BATCH_SIZE,
) -> int:
    """在同步事务中按批次删除已过期的幂等记录，避免大表长事务锁表。"""
    cutoff = now if now is not None else _utc_now_naive()
    if cutoff.tzinfo is not None:
        cutoff = cutoff.astimezone(UTC).replace(tzinfo=None)
    total_deleted = 0
    while True:
        batch_ids = list(
            session.scalars(
                select(IdempotencyRecord.id)
                .where(IdempotencyRecord.expires_at <= cutoff)
                .order_by(IdempotencyRecord.id.asc())
                .limit(batch_size),
            ).all(),
        )
        if not batch_ids:
            break
        result = session.execute(
            delete(IdempotencyRecord).where(IdempotencyRecord.id.in_(batch_ids)),
        )
        deleted = int(getattr(result, "rowcount", 0) or 0)
        session.commit()
        total_deleted += deleted
        if len(batch_ids) < batch_size:
            break
    return total_deleted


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
