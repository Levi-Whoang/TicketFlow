"""最小链路探针任务（用于验证 Worker 与 Redis Broker 连通性）。"""

from app.tasks.celery_app import celery_app


@celery_app.task(name="ticketflow.ping")
def ping_task(value: str = "pong") -> str:
    """返回探针响应，证明 Worker 可经 Redis 正常消费任务。"""
    return f"ok:{value}"
