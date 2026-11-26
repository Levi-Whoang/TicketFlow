"""幂等初始化内置角色、管理员账号与可选演示账号。"""

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import Settings, load_settings
from app.core.security.passwords import hash_password
from app.domain.sla import DEFAULT_SLA_RULES
from app.infrastructure.sync_database import SyncDatabase
from app.models import BUILTIN_ROLE_DETAILS, Role, SlaRule, User, UserRole


@dataclass(frozen=True, slots=True)
class SeedAccountSpec:
    """种子账号规格。"""

    username: str
    email: str
    role_codes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SeedSummary:
    """种子执行统计。"""

    roles_created: int
    users_created: int
    users_existing: int
    demo_seeded: bool
    sla_rules_created: int = 0


DEMO_ACCOUNT_SPECS: tuple[SeedAccountSpec, ...] = (
    SeedAccountSpec(
        username="employee1",
        email="employee1@ticketflow.com",
        role_codes=("employee",),
    ),
    SeedAccountSpec(
        username="employee2",
        email="employee2@ticketflow.com",
        role_codes=("employee",),
    ),
    SeedAccountSpec(
        username="tech1",
        email="tech1@ticketflow.com",
        role_codes=("employee", "technician"),
    ),
    SeedAccountSpec(
        username="tech2",
        email="tech2@ticketflow.com",
        role_codes=("employee", "technician"),
    ),
)


def _ensure_builtin_roles(session: Session) -> tuple[dict[str, Role], int]:
    """确保内置角色全部存在。"""
    existing = {
        role.code: role
        for role in session.scalars(
            select(Role).where(Role.code.in_(BUILTIN_ROLE_DETAILS.keys())),
        ).all()
    }
    created = 0
    for code, (name, description) in BUILTIN_ROLE_DETAILS.items():
        if code in existing:
            continue
        role = Role(code=code, name=name, description=description)
        session.add(role)
        existing[code] = role
        created += 1
    if created:
        session.flush()
    return existing, created


def _ensure_account(
    session: Session,
    roles_by_code: dict[str, Role],
    spec: SeedAccountSpec,
    password: str,
) -> bool:
    """幂等创建或补齐角色关联；返回是否新创建了账号。"""
    existing = session.scalar(
        select(User).where(
            or_(User.username == spec.username, User.email == spec.email),
        ),
    )
    required_role_codes = sorted(set(spec.role_codes) | {"employee"})
    if existing is not None:
        existing_role_ids = set(
            session.scalars(
                select(UserRole.role_id).where(UserRole.user_id == existing.id),
            ).all(),
        )
        for code in required_role_codes:
            role_id = roles_by_code[code].id
            if role_id not in existing_role_ids:
                session.add(UserRole(user_id=existing.id, role_id=role_id))
        return False

    user = User(
        username=spec.username,
        email=spec.email,
        password_hash=hash_password(password),
        is_active=True,
        must_change_password=False,
        user_roles=[UserRole(role=roles_by_code[code]) for code in required_role_codes],
    )
    session.add(user)
    session.flush()
    return True


def seed_default_sla_rules(session: Session) -> int:
    """幂等初始化 12 组默认（类型 × 优先级）SLA 规则模板，不覆盖已有配置。"""
    existing_pairs = {
        (rule.ticket_type, rule.priority) for rule in session.scalars(select(SlaRule)).all()
    }
    created = 0
    for spec in DEFAULT_SLA_RULES:
        pair = (spec.ticket_type.value, spec.priority.value)
        if pair in existing_pairs:
            continue
        session.add(
            SlaRule(
                ticket_type=spec.ticket_type.value,
                priority=spec.priority.value,
                response_minutes=spec.response_minutes,
                resolution_minutes=spec.resolution_minutes,
                warning_before_minutes=spec.warning_before_minutes,
                is_enabled=True,
            ),
        )
        existing_pairs.add(pair)
        created += 1
    if created:
        session.flush()
    return created


def seed_initial_accounts(session: Session, settings: Settings) -> SeedSummary:
    """在同步事务内幂等初始化内置角色、默认 SLA 规则、管理员账号与可选演示账号。"""
    roles_by_code, roles_created = _ensure_builtin_roles(session)
    sla_rules_created = seed_default_sla_rules(session)

    users_created = 0
    users_existing = 0

    admin_spec = SeedAccountSpec(
        username=settings.seed_admin_username,
        email=settings.seed_admin_email,
        role_codes=("employee", "admin"),
    )
    if _ensure_account(
        session,
        roles_by_code,
        admin_spec,
        settings.seed_admin_password.get_secret_value(),
    ):
        users_created += 1
    else:
        users_existing += 1

    if settings.demo_seed_enabled:
        demo_password = settings.seed_demo_password.get_secret_value()
        for spec in DEMO_ACCOUNT_SPECS:
            if _ensure_account(session, roles_by_code, spec, demo_password):
                users_created += 1
            else:
                users_existing += 1

    session.commit()
    return SeedSummary(
        roles_created=roles_created,
        users_created=users_created,
        users_existing=users_existing,
        demo_seeded=settings.demo_seed_enabled,
        sla_rules_created=sla_rules_created,
    )


def run_seed(settings: Settings | None = None) -> SeedSummary:
    """使用独立短生命周期同步数据库连接执行 Seed。"""
    runtime_settings = settings or load_settings()
    database = SyncDatabase.create(
        runtime_settings.sync_database_url.get_secret_value(),
    )
    try:
        with database.session_factory() as session:
            return seed_initial_accounts(session, runtime_settings)
    finally:
        database.dispose()


if __name__ == "__main__":
    summary = run_seed()
    print(
        f"Seed completed: roles_created={summary.roles_created}, "
        f"users_created={summary.users_created}, "
        f"users_existing={summary.users_existing}, "
        f"demo_seeded={summary.demo_seeded}",
    )
