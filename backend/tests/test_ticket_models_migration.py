from pathlib import Path
from urllib.parse import urlparse

from alembic.config import Config
from sqlalchemy import create_engine, event, text

from alembic import command
from app.config import Settings
from app.infrastructure.mysql_timezone import set_mysql_session_timezone
from app.models import Base

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_ticket_models_registered_in_metadata() -> None:
    expected = {
        "tickets",
        "ticket_status_history",
        "comments",
        "audit_logs",
    }
    assert expected.issubset(Base.metadata.tables.keys())


def test_empty_mysql_database_migrates_ticket_domain_tables_and_indexes(
    mysql_test_settings: Settings,
    migrated_mysql_test_database: None,
) -> None:
    del migrated_mysql_test_database
    database_url = mysql_test_settings.test_sync_database_url.get_secret_value()
    if urlparse(database_url).path.strip("/") != "ticketflow_test":
        raise RuntimeError("拒绝在 ticketflow_test 之外重置迁移")

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.downgrade(config, "base")
    command.upgrade(config, "head")

    engine = create_engine(database_url, pool_pre_ping=True)
    event.listen(engine, "connect", set_mysql_session_timezone)
    try:
        with engine.connect() as connection:
            tables = set(
                connection.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = DATABASE()",
                    ),
                ).scalars(),
            )
            assert {
                "tickets",
                "ticket_status_history",
                "comments",
                "audit_logs",
            }.issubset(tables)

            indexes = set(
                connection.execute(
                    text(
                        "SELECT DISTINCT index_name FROM information_schema.statistics "
                        "WHERE table_schema = DATABASE() "
                        "AND table_name IN ("
                        "'tickets', 'ticket_status_history', 'comments', 'audit_logs'"
                        ")",
                    ),
                ).scalars(),
            )
            assert {
                "ix_tickets_status_updated_at",
                "ix_tickets_submitted_deleted_created",
                "ix_tickets_assignee_status_updated",
                "ix_tickets_type_priority",
                "ix_ticket_status_history_ticket_created",
                "ix_comments_ticket_visibility_created",
                "ix_audit_logs_ticket_created",
            }.issubset(indexes)
    finally:
        engine.dispose()
