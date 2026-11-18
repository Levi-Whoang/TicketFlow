"""MySQL connection timezone configuration."""

from typing import Any


def set_mysql_session_timezone(dbapi_connection: Any, connection_record: Any) -> None:
    """Make naive MySQL DATETIME values and server defaults represent UTC."""
    del connection_record
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SET time_zone = '+00:00'")
    finally:
        cursor.close()
