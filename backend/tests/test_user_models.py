from typing import Any, cast

import pytest
from sqlalchemy import DateTime, Integer, String, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import BUILTIN_ROLE_DETAILS, Base, Role, User, UserRole


def _new_user(username: str, email: str) -> User:
    return User(
        username=username,
        email=email,
        password_hash="argon2id$test-hash",
    )


def _new_role(code: str) -> Role:
    return Role(code=code, name=code.title(), description="test role")


def test_user_rbac_tables_and_fields_are_registered() -> None:
    assert {"users", "roles", "user_roles"}.issubset(Base.metadata.tables)

    users = Base.metadata.tables["users"]
    assert isinstance(users.c.username.type, String)
    assert isinstance(users.c.email.type, String)
    assert isinstance(users.c.password_hash.type, String)
    assert isinstance(users.c.token_version.type, Integer)
    assert isinstance(users.c.last_login_at.type, DateTime)
    assert users.c.username.unique is True
    assert users.c.email.unique is True
    assert users.c.token_version.nullable is False
    assert users.c.token_version.server_default is not None

    roles = Base.metadata.tables["roles"]
    assert roles.c.code.unique is True

    user_roles = Base.metadata.tables["user_roles"]
    primary_key = cast(Any, user_roles.primary_key)
    assert {column.name for column in primary_key.columns} == {"user_id", "role_id"}
    assert user_roles.c.created_at.nullable is False
    assert {foreign_key.target_fullname for foreign_key in user_roles.foreign_keys} == {
        "users.id",
        "roles.id",
    }


def test_builtin_role_codes_cover_all_initial_roles() -> None:
    assert set(BUILTIN_ROLE_DETAILS) == {"employee", "technician", "admin"}


def test_user_token_version_defaults_and_increments(sync_mysql_session: Session) -> None:
    result = sync_mysql_session.connection().exec_driver_sql(
        "INSERT INTO users (username, email, password_hash) "
        "VALUES ('token-version', 'token-version@example.test', 'test-hash')",
    )
    assert result.lastrowid is not None
    user_id = result.lastrowid
    assert (
        sync_mysql_session.execute(
            text("SELECT token_version FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
        == 0
    )

    sync_mysql_session.execute(
        text(
            "UPDATE users SET token_version = token_version + 1 WHERE id = :user_id",
        ),
        {"user_id": user_id},
    )
    assert (
        sync_mysql_session.execute(
            text("SELECT token_version FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
        == 1
    )


def test_mysql_rejects_duplicate_username(sync_mysql_session: Session) -> None:
    sync_mysql_session.add_all(
        [
            _new_user("duplicate-name", "first@example.test"),
            _new_user("duplicate-name", "second@example.test"),
        ],
    )
    with pytest.raises(IntegrityError):
        sync_mysql_session.flush()
    sync_mysql_session.rollback()


def test_mysql_rejects_duplicate_email(sync_mysql_session: Session) -> None:
    sync_mysql_session.add_all(
        [
            _new_user("first-name", "duplicate@example.test"),
            _new_user("second-name", "duplicate@example.test"),
        ],
    )
    with pytest.raises(IntegrityError):
        sync_mysql_session.flush()
    sync_mysql_session.rollback()


def test_mysql_rejects_duplicate_role_code(sync_mysql_session: Session) -> None:
    sync_mysql_session.add_all([_new_role("employee"), _new_role("employee")])
    with pytest.raises(IntegrityError):
        sync_mysql_session.flush()
    sync_mysql_session.rollback()


def test_user_can_have_multiple_roles(sync_mysql_session: Session) -> None:
    user = _new_user("multi-role", "multi-role@example.test")
    roles = [_new_role("employee"), _new_role("technician")]
    sync_mysql_session.add_all([user, *roles])
    sync_mysql_session.flush()
    sync_mysql_session.add_all(
        [UserRole(user_id=user.id, role_id=role.id) for role in roles],
    )
    sync_mysql_session.flush()

    assigned_codes = sync_mysql_session.scalars(
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
        .order_by(Role.code),
    ).all()
    assert assigned_codes == ["employee", "technician"]


def test_mysql_rejects_duplicate_user_role_association(sync_mysql_session: Session) -> None:
    user = _new_user("duplicate-association", "duplicate-association@example.test")
    role = _new_role("employee")
    sync_mysql_session.add_all([user, role])
    sync_mysql_session.flush()
    sync_mysql_session.add_all(
        [
            UserRole(user_id=user.id, role_id=role.id),
            UserRole(user_id=user.id, role_id=role.id),
        ],
    )
    with pytest.raises(IntegrityError):
        sync_mysql_session.flush()
    sync_mysql_session.rollback()


def test_mysql_connection_session_uses_utc(sync_mysql_session: Session) -> None:
    timezone = sync_mysql_session.execute(text("SELECT @@session.time_zone")).scalar_one()
    assert timezone == "+00:00"

    session_now, utc_now = sync_mysql_session.execute(
        text("SELECT NOW(), UTC_TIMESTAMP()"),
    ).one()
    assert session_now == utc_now
