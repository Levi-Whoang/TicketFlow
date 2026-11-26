"""Celery 应用工厂、Redis Broker 与 Beat 定时调度配置。"""

from celery import Celery

from app.config import Settings, load_settings


def create_celery_app(settings: Settings | None = None) -> Celery:
    """按统一配置创建 Celery 实例并挂载 Beat 定时调度表。"""
    runtime_settings = settings or load_settings()
    app = Celery(
        "ticketflow",
        broker=runtime_settings.celery_broker_url.get_secret_value(),
        backend=runtime_settings.celery_result_backend.get_secret_value(),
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

__all__ = ["celery_app", "create_celery_app"]
