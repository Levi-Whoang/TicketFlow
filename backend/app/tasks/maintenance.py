"""定期维护任务：清理已过期幂等记录。"""

from app.infrastructure.idempotency_cleanup import run_idempotency_cleanup
from app.tasks.celery_app import celery_app


@celery_app.task(name="ticketflow.maintenance.purge_expired_idempotency")
def purge_expired_idempotency_task() -> int:
    """使用独立同步数据库连接清理过期幂等记录。"""
    return run_idempotency_cleanup()
