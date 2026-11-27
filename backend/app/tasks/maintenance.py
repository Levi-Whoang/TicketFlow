"""定期维护任务：清理已过期幂等记录。"""

from app.config import load_settings
from app.infrastructure.idempotency_cleanup import purge_expired_idempotency_records
from app.infrastructure.sync_database import get_shared_sync_database
from app.tasks.celery_app import celery_app


@celery_app.task(name="ticketflow.maintenance.purge_expired_idempotency")
def purge_expired_idempotency_task() -> int:
    """复用 Worker 同步数据库连接池分批清理过期幂等记录。"""
    settings = load_settings()
    database = get_shared_sync_database(settings.sync_database_url.get_secret_value())
    with database.session_factory() as session:
        return purge_expired_idempotency_records(session)
