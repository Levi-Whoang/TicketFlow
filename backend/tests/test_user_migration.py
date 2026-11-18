from pathlib import Path
from urllib.parse import urlparse

from alembic.config import Config
from sqlalchemy import create_engine, event, text

from alembic import command
from app.config import Settings
from app.infrastructure.mysql_timezone import set_mysql_session_timezone

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_empty_mysql_database_migrates_user_rbac_models(
    mysql_test_settings: Settings,
    migrated_mysql_test_database: None,
) -> None:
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
            table_names = set(
                connection.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = DATABASE()",
                    ),
                ).scalars(),
            )
            assert {"users", "roles", "user_roles", "alembic_version"}.issubset(
                table_names,
            )

            role_codes = set(connection.execute(text("SELECT code FROM roles")).scalars())
            assert role_codes == {"employee", "technician", "admin"}

            constraints = connection.execute(
                text(
                    "SELECT table_name, constraint_name, constraint_type "
                    "FROM information_schema.table_constraints "
                    "WHERE table_schema = DATABASE() "
                    "AND table_name IN ('users', 'roles', 'user_roles')",
                ),
            ).all()
            unique_constraints = {
                (table_name, constraint_name)
                for table_name, constraint_name, constraint_type in constraints
                if constraint_type == "UNIQUE"
            }
            assert ("users", "uq_users_username") in unique_constraints
            assert ("users", "uq_users_email") in unique_constraints
            assert ("roles", "uq_roles_code") in unique_constraints
    finally:
        engine.dispose()
