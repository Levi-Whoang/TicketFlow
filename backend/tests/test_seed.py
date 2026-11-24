from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings
from app.core.security.passwords import verify_password
from app.infrastructure.seed import DEMO_ACCOUNT_SPECS, run_seed, seed_initial_accounts
from app.models import BUILTIN_ROLE_DETAILS, Role, User, UserRole


def test_seed_creates_admin_and_demo_accounts_idempotently(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "demo_seed_enabled": True,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )

    first = seed_initial_accounts(sync_mysql_session, settings)
    second = seed_initial_accounts(sync_mysql_session, settings)

    expected_user_count = 1 + len(DEMO_ACCOUNT_SPECS)
    assert first.roles_created == len(BUILTIN_ROLE_DETAILS)
    assert first.users_created == expected_user_count
    assert first.users_existing == 0
    assert first.demo_seeded is True

    assert second.roles_created == 0
    assert second.users_created == 0
    assert second.users_existing == expected_user_count
    assert second.demo_seeded is True

    total_roles = sync_mysql_session.scalar(select(func.count()).select_from(Role))
    total_users = sync_mysql_session.scalar(select(func.count()).select_from(User))
    assert total_roles == len(BUILTIN_ROLE_DETAILS)
    assert total_users == expected_user_count

    users = {
        user.username: user
        for user in sync_mysql_session.scalars(
            select(User).options(selectinload(User.user_roles).selectinload(UserRole.role)),
        ).all()
    }
    admin = users[settings.seed_admin_username]
    assert admin.must_change_password is False
    assert admin.is_active is True
    assert sorted(link.role.code for link in admin.user_roles) == ["admin", "employee"]
    assert verify_password(
        settings.seed_admin_password.get_secret_value(),
        admin.password_hash,
    )

    tech1 = users["tech1"]
    assert sorted(link.role.code for link in tech1.user_roles) == ["employee", "technician"]
    assert verify_password(
        settings.seed_demo_password.get_secret_value(),
        tech1.password_hash,
    )


def test_seed_skips_demo_accounts_when_disabled(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "demo_seed_enabled": False,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )

    summary = seed_initial_accounts(sync_mysql_session, settings)

    assert summary.roles_created == len(BUILTIN_ROLE_DETAILS)
    assert summary.users_created == 1
    assert summary.demo_seeded is False

    usernames = list(sync_mysql_session.scalars(select(User.username)).all())
    assert usernames == [settings.seed_admin_username]


def test_run_seed_uses_independent_sync_database(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    del sync_mysql_session
    settings = mysql_test_settings.model_copy(
        update={
            "demo_seed_enabled": False,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )

    first = run_seed(settings)
    second = run_seed(settings)

    assert first.users_created == 1
    assert second.users_created == 0
    assert second.users_existing == 1
