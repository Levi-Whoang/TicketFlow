"""Celery 应用工厂、Redis Broker 与 Beat 定时调度配置。"""

import logging

from celery import Celery

from app.config import Settings, SettingsError, load_settings

logger = logging.getLogger("ticketflow.celery")

_FALLBACK_BROKER_URL = "redis://127.0.0.1:6379/0"
_FALLBACK_BACKEND_URL = "redis://127.0.0.1:6379/1"


def create_celery_app(settings: Settings | None = None) -> Celery:
    """按统一配置创建 Celery 实例并挂载 Beat 定时调度表；无 .env 导入时不崩溃。"""
    broker_url = _FALLBACK_BROKER_URL
    backend_url = _FALLBACK_BACKEND_URL
    runtime_settings = settings
    if runtime_settings is None:
        try:
            runtime_settings = load_settings()
        except SettingsError:
            runtime_settings = None
    if runtime_settings is not None:
        broker_url = runtime_settings.celery_broker_url.get_secret_value()
        backend_url = runtime_settings.celery_result_backend.get_secret_value()

    app = Celery(
        "ticketflow",
        broker=broker_url,
        backend=backend_url,
        include=[
            "app.tasks.ping",
            "app.tasks.notifications",
            "app.tasks.sla",
            "app.tasks.maintenance",
        ],
    )
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,
        broker_connection_retry_on_startup=True,
        broker_transport_options={
            "socket_connect_timeout": 1.0,
            "socket_timeout": 1.0,
        },
        beat_schedule={
            "scan-sla-deadlines-every-minute": {
                "task": "ticketflow.sla.scan_deadlines",
                "schedule": 60.0,
            },
            "purge-expired-idempotency-hourly": {
                "task": "ticketflow.maintenance.purge_expired_idempotency",
                "schedule": 3600.0,
            },
        },
    )
    return app


celery_app = create_celery_app()


def send_email_notification_sync(
    *,
    to_emails: list[str],
    subject: str,
    body_text: str,
) -> bool:
    """向 Celery Broker 非重试短超时投递邮件发送任务；异常仅告警不抛出。"""
    if not to_emails:
        return False
    try:
        celery_app.send_task(
            "ticketflow.notifications.send_email",
            args=[to_emails, subject, body_text],
            retry=False,
        )
        return True
    except Exception:
        logger.warning("异步邮件任务投递失败，已提交的业务状态与站内通知不受影响")
        return False


__all__ = ["celery_app", "create_celery_app", "send_email_notification_sync"]
