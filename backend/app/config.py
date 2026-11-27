"""应用配置。"""

import ipaddress
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_WEAK_PRODUCTION_JWT_SECRETS = frozenset(
    {
        "replace-with-at-least-32-random-characters",
        "ticketflow-compose-default-secret-change-me-32chars",
    },
)
_WEAK_PRODUCTION_PASSWORDS = frozenset(
    {
        "Admin123456!",
        "Demo123456!!",
        "replace-with-admin-password",
        "replace-with-demo-password",
    },
)


class SettingsError(RuntimeError):
    """配置校验失败。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("配置校验失败: " + "; ".join(errors))


class Settings(BaseSettings):
    """统一读取环境配置。"""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "TicketFlow"
    app_env: Literal["local", "test", "production"] = "local"
    debug: bool = False
    api_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    database_url: SecretStr
    sync_database_url: SecretStr
    test_database_url: SecretStr
    test_sync_database_url: SecretStr

    redis_url: SecretStr
    test_redis_url: SecretStr | None = None
    celery_broker_url: SecretStr
    celery_result_backend: SecretStr

    jwt_secret_key: SecretStr
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30

    smtp_host: str = "127.0.0.1"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from_email: str = "noreply@ticketflow.local"
    smtp_starttls: bool = False
    smtp_timeout_seconds: int = 10

    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173"],
    )
    trusted_proxy_cidrs: list[str] = Field(
        default_factory=lambda: ["127.0.0.1/32", "::1/128"],
    )
    demo_seed_enabled: bool = False
    seed_admin_username: str = "admin"
    seed_admin_email: str = "admin@ticketflow.com"
    seed_admin_password: SecretStr = SecretStr("Admin123456!")
    seed_demo_password: SecretStr = SecretStr("Demo123456!!")
    idempotency_ttl_hours: int = 24
    stats_cache_ttl_seconds: int = 60

    rate_limit_enabled: bool = True
    rate_limit_login_max_requests: int = 10
    rate_limit_login_window_seconds: int = 60
    rate_limit_login_identifier_max_requests: int = 20
    rate_limit_login_identifier_window_seconds: int = 60
    rate_limit_password_change_max_requests: int = 5
    rate_limit_password_change_window_seconds: int = 60
    rate_limit_ticket_create_max_requests: int = 20
    rate_limit_ticket_create_window_seconds: int = 60
    rate_limit_comment_create_max_requests: int = 30
    rate_limit_comment_create_window_seconds: int = 60


def _format_validation_errors(exc: ValidationError) -> list[str]:
    errors: list[str] = []
    for item in exc.errors(
        include_input=False,
        include_context=False,
        include_url=False,
    ):
        field = ".".join(str(part) for part in item["loc"])
        errors.append(f"{field}: {item['msg']}")
    return errors


def _safe_parse_url(raw: str) -> tuple[str | None, str | None, int | None, str | None]:
    """安全解析 URL，返回 (scheme, hostname, port, path)；非法时抛出 ValueError。"""
    parsed = urlparse(raw)
    _ = parsed.port  # 触发非法端口或畸形 IPv6 校验
    return parsed.scheme, parsed.hostname, parsed.port, parsed.path


def _url_error(
    name: str,
    value: SecretStr,
    schemes: tuple[str, ...],
    *,
    require_database: bool = False,
) -> str | None:
    try:
        scheme, hostname, _port, path = _safe_parse_url(value.get_secret_value())
    except ValueError:
        return f"{name}: 不是有效 URL"

    if scheme not in schemes:
        return f"{name}: 协议必须是 {', '.join(schemes)}"
    if not hostname:
        return f"{name}: 缺少主机名"
    if require_database and not (path or "").strip("/"):
        return f"{name}: 缺少数据库名"
    return None


def _extract_db_name(value: SecretStr) -> str | None:
    try:
        _scheme, _host, _port, path = _safe_parse_url(value.get_secret_value())
    except ValueError:
        return None
    return (path or "").strip("/")


def validate_runtime_settings(settings: Settings) -> Settings:
    """校验启动所需关键配置。"""
    errors: list[str] = []

    database_checks = (
        ("database_url", ("mysql+asyncmy",), True),
        ("sync_database_url", ("mysql+pymysql",), True),
        ("test_database_url", ("mysql+asyncmy",), True),
        ("test_sync_database_url", ("mysql+pymysql",), True),
        ("redis_url", ("redis", "rediss"), False),
        ("celery_broker_url", ("redis", "rediss"), False),
        ("celery_result_backend", ("redis", "rediss"), False),
    )
    for field, schemes, require_database in database_checks:
        value = getattr(settings, field)
        error = _url_error(
            field,
            value,
            schemes,
            require_database=require_database,
        )
        if error:
            errors.append(error)
    if settings.test_redis_url is not None:
        error = _url_error(
            "test_redis_url",
            settings.test_redis_url,
            ("redis", "rediss"),
            require_database=False,
        )
        if error:
            errors.append(error)

    jwt_secret = settings.jwt_secret_key.get_secret_value()
    if len(jwt_secret) < 32:
        errors.append("jwt_secret_key: 长度至少为 32")
    if settings.jwt_algorithm != "HS256":
        errors.append("jwt_algorithm: 第一版仅支持 HS256")
    if not 1 <= settings.access_token_expire_minutes <= 1440:
        errors.append("access_token_expire_minutes: 必须在 1 到 1440 之间")

    if not settings.api_prefix.startswith("/") or settings.api_prefix.endswith("/"):
        errors.append("api_prefix: 必须以 / 开头且不能以 / 结尾")
    if not 1 <= settings.smtp_port <= 65535:
        errors.append("smtp_port: 必须在 1 到 65535 之间")
    if settings.smtp_timeout_seconds <= 0:
        errors.append("smtp_timeout_seconds: 必须大于 0")
    if not settings.cors_origins:
        errors.append("cors_origins: 至少需要一个来源")
    for origin in settings.cors_origins:
        try:
            parsed_origin = urlparse(origin)
            _ = parsed_origin.port
        except ValueError:
            errors.append("cors_origins: 每项必须是有效的 http/https 来源")
            break
        if (
            parsed_origin.scheme not in {"http", "https"}
            or not parsed_origin.netloc
            or parsed_origin.path not in ("",)
            or parsed_origin.params
            or parsed_origin.query
            or parsed_origin.fragment
            or origin.endswith("/")
        ):
            errors.append("cors_origins: 每项必须是有效的 http/https 来源且不能包含路径或尾斜杠")
            break

    for cidr in settings.trusted_proxy_cidrs:
        try:
            ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            errors.append("trusted_proxy_cidrs: 每项必须是有效的 IP 或 CIDR 网段")
            break

    admin_pwd = settings.seed_admin_password.get_secret_value()
    demo_pwd = settings.seed_demo_password.get_secret_value()
    if not 12 <= len(admin_pwd) <= 128 or not admin_pwd.strip():
        errors.append("seed_admin_password: 长度必须在 12 到 128 个非空白字符之间")
    if not 12 <= len(demo_pwd) <= 128 or not demo_pwd.strip():
        errors.append("seed_demo_password: 长度必须在 12 到 128 个非空白字符之间")

    if settings.app_env == "production":
        if settings.debug:
            errors.append("debug: 生产环境必须关闭")
        if settings.demo_seed_enabled:
            errors.append("demo_seed_enabled: 生产环境必须关闭演示账号播种")
        if jwt_secret in _WEAK_PRODUCTION_JWT_SECRETS:
            errors.append("jwt_secret_key: 生产环境禁止使用默认或占位密钥")
        if admin_pwd in _WEAK_PRODUCTION_PASSWORDS:
            errors.append("seed_admin_password: 生产环境禁止使用默认或占位口令")
        if demo_pwd in _WEAK_PRODUCTION_PASSWORDS:
            errors.append("seed_demo_password: 生产环境禁止使用默认或占位口令")

    if not 1 <= settings.idempotency_ttl_hours <= 720:
        errors.append("idempotency_ttl_hours: 必须在 1 到 720 小时之间")
    if not 1 <= settings.stats_cache_ttl_seconds <= 3600:
        errors.append("stats_cache_ttl_seconds: 必须在 1 到 3600 秒之间")
    for rl_field in (
        "rate_limit_login_max_requests",
        "rate_limit_login_window_seconds",
        "rate_limit_login_identifier_max_requests",
        "rate_limit_login_identifier_window_seconds",
        "rate_limit_password_change_max_requests",
        "rate_limit_password_change_window_seconds",
        "rate_limit_ticket_create_max_requests",
        "rate_limit_ticket_create_window_seconds",
        "rate_limit_comment_create_max_requests",
        "rate_limit_comment_create_window_seconds",
    ):
        if getattr(settings, rl_field) <= 0:
            errors.append(f"{rl_field}: 必须大于 0")

    development_db = _extract_db_name(settings.database_url)
    sync_development_db = _extract_db_name(settings.sync_database_url)
    test_db = _extract_db_name(settings.test_database_url)
    test_sync_db = _extract_db_name(settings.test_sync_database_url)

    if development_db and sync_development_db and development_db != sync_development_db:
        errors.append("sync_database_url: 必须与异步业务数据库相同")
    if settings.app_env != "test" and development_db and development_db == test_db:
        errors.append("test_database_url: 测试数据库不能与开发数据库相同")
    if test_db and test_sync_db and test_db != test_sync_db:
        errors.append("test_sync_database_url: 必须与异步测试数据库相同")

    if errors:
        raise SettingsError(errors)
    return settings


def load_settings(env_file: Path | None = PROJECT_ROOT / ".env") -> Settings:
    """加载并校验配置。"""
    try:
        settings = Settings(_env_file=env_file)
    except ValidationError as exc:
        raise SettingsError(_format_validation_errors(exc)) from None
    return validate_runtime_settings(settings)
