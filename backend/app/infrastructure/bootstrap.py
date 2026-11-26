"""容器启动自动引导：等待 MySQL 就绪、执行 Alembic 迁移与幂等 Seed 初始化。"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from alembic.config import Config
from sqlalchemy import text

from alembic import command
from app.config import Settings, load_settings
from app.infrastructure.seed import run_seed
from app.infrastructure.sync_database import SyncDatabase

logger = logging.getLogger("ticketflow.bootstrap")
BACKEND_ROOT = Path(__file__).resolve().parents[2]


def wait_for_mysql(
    sync_database_url: str,
    *,
    max_attempts: int = 30,
    delay_seconds: float = 2.0,
) -> None:
    """轮询等待 MySQL 可接受同步连接，避免容器冷启动竞态失败。"""
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        db = SyncDatabase.create(sync_database_url)
        try:
            with db.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("MySQL 已就绪（第 %d 次探测成功）", attempt)
            return
        except Exception as exc:
            last_error = exc
            logger.warning(
                "等待 MySQL 就绪中（%d/%d），%s 秒后重试",
                attempt,
                max_attempts,
                delay_seconds,
            )
            time.sleep(delay_seconds)
        finally:
            db.dispose()
    raise RuntimeError(f"MySQL 在 {max_attempts} 次探测后仍不可用") from last_error


def run_alembic_upgrade_head(sync_database_url: str) -> None:
    """以编程方式执行 Alembic upgrade head。"""
    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", sync_database_url.replace("%", "%%"))
    command.upgrade(alembic_cfg, "head")
    logger.info("Alembic 数据库迁移已升级至 head")


def bootstrap_database(settings: Settings) -> None:
    """执行完整幂等初始化流程：等库 -> 迁移 -> Seed。"""
    sync_url = settings.sync_database_url.get_secret_value()
    wait_for_mysql(sync_url)
    run_alembic_upgrade_head(sync_url)
    summary = run_seed(settings)
    print(
        f"Bootstrap completed: roles_created={summary.roles_created}, "
        f"users_created={summary.users_created}, "
        f"users_existing={summary.users_existing}, "
        f"sla_rules_created={summary.sla_rules_created}, "
        f"demo_seeded={summary.demo_seeded}",
    )


def main() -> None:
    """命令行入口：python -m app.infrastructure.bootstrap。"""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    bootstrap_database(settings)


if __name__ == "__main__":
    main()
