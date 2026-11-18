"""MySQL 连接会话时区配置。"""

from typing import Any


def set_mysql_session_timezone(dbapi_connection: Any, connection_record: Any) -> None:
    """将无时区 MySQL DATETIME 和数据库默认时间统一解释为 UTC。"""
    del connection_record
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SET time_zone = '+00:00'")
    finally:
        cursor.close()
