import ast
from pathlib import Path

from app.tasks.celery_app import celery_app
from app.tasks.notifications import send_email_task
from app.tasks.ping import ping_task

BACKEND_APP_ROOT = Path(__file__).resolve().parents[1] / "app"

FORBIDDEN_PREFIXES = (
    "fastapi",
    "starlette",
    "sqlalchemy.ext.asyncio",
    "app.api",
    "app.main",
    "app.infrastructure.database",
)


def _iter_imported_modules(file_path: Path) -> list[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return imports


def test_celery_tasks_and_sync_sla_scanner_do_not_import_asgi_or_async_db() -> None:
    """G-05: 静态 AST 检查阻止 Celery 任务与同步 SLA 扫描器导入 FastAPI 或异步 Session。"""
    target_files = [
        *sorted((BACKEND_APP_ROOT / "tasks").rglob("*.py")),
        BACKEND_APP_ROOT / "services" / "sla_scan.py",
        BACKEND_APP_ROOT / "infrastructure" / "idempotency_cleanup.py",
    ]
    assert target_files

    violations: list[str] = []
    for path in target_files:
        for imported in _iter_imported_modules(path):
            if any(
                imported == prefix or imported.startswith(f"{prefix}.")
                for prefix in FORBIDDEN_PREFIXES
            ):
                violations.append(f"{path.name} imports forbidden module {imported}")

    assert violations == []


def test_domain_and_service_layer_dependency_boundaries() -> None:
    """一审架构守卫：domain 不依赖框架/API/基础设施，services 不反向依赖 app.api。"""
    domain_forbidden = (
        "fastapi",
        "starlette",
        "sqlalchemy",
        "app.api",
        "app.services",
        "app.repositories",
        "app.infrastructure",
        "app.tasks",
        "app.core.errors",
    )
    service_forbidden = (
        "fastapi",
        "starlette",
        "app.api",
    )

    violations: list[str] = []
    for path in sorted((BACKEND_APP_ROOT / "domain").rglob("*.py")):
        for imported in _iter_imported_modules(path):
            if any(
                imported == prefix or imported.startswith(f"{prefix}.")
                for prefix in domain_forbidden
            ):
                violations.append(f"domain/{path.name} imports forbidden module {imported}")

    for path in sorted((BACKEND_APP_ROOT / "services").rglob("*.py")):
        for imported in _iter_imported_modules(path):
            if any(
                imported == prefix or imported.startswith(f"{prefix}.")
                for prefix in service_forbidden
            ):
                violations.append(f"services/{path.name} imports forbidden module {imported}")

    assert violations == []


def test_celery_beat_schedule_and_task_retry_configuration() -> None:
    """G-12 & G-16: 校验 Beat 周期调度配置、任务注册与邮件任务重试策略。"""
    schedule = celery_app.conf.beat_schedule
    assert "scan-sla-deadlines-every-minute" in schedule
    assert schedule["scan-sla-deadlines-every-minute"]["task"] == "ticketflow.sla.scan_deadlines"
    assert "purge-expired-idempotency-hourly" in schedule
    assert (
        schedule["purge-expired-idempotency-hourly"]["task"]
        == "ticketflow.maintenance.purge_expired_idempotency"
    )

    assert ping_task("health") == "ok:health"
    assert send_email_task.retry_kwargs["max_retries"] == 3
    assert OSError in send_email_task.autoretry_for
