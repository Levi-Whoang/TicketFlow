"""SLA 定时扫描任务（严格使用独立同步 Engine/Session）。"""

from datetime import datetime

from app.config import Settings, load_settings
from app.infrastructure.mail import MailSender
from app.infrastructure.sync_database import SyncDatabase
from app.services.sla_scan import scan_sla_deadlines_sync
from app.tasks.celery_app import celery_app


def execute_sla_scan(
    *,
    settings: Settings | None = None,
    reference_time: datetime | None = None,
    mail_sender: MailSender | None = None,
) -> dict[str, int]:
    """创建短生命周期同步数据库设施执行 SLA 扫描，并在结束后释放连接池。"""
    runtime_settings = settings or load_settings()
    database = SyncDatabase.create(
        runtime_settings.sync_database_url.get_secret_value(),
    )
    try:
        with database.session_factory() as session:
            summary = scan_sla_deadlines_sync(
                session,
                runtime_settings,
                now=reference_time,
                mail_sender=mail_sender,
            )
            return {
                "scanned_tickets": summary.scanned_tickets,
                "events_created": summary.events_created,
                "notifications_created": summary.notifications_created,
                "emails_sent": summary.emails_sent,
                "duplicates_skipped": summary.duplicates_skipped,
            }
    finally:
        database.dispose()


@celery_app.task(name="ticketflow.sla.scan_deadlines")
def scan_sla_deadlines_task(reference_time_iso: str | None = None) -> dict[str, int]:
    """Celery Beat 定时触发的 SLA 预警与超时扫描任务。"""
    ref_time = datetime.fromisoformat(reference_time_iso) if reference_time_iso else None
    return execute_sla_scan(reference_time=ref_time)
