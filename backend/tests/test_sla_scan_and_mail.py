from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Lock

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.security.passwords import hash_password
from app.infrastructure.mail import EmailMessage, InMemoryMailSender
from app.infrastructure.sync_database import SyncDatabase
from app.models import (
    BUILTIN_ROLE_DETAILS,
    Notification,
    Role,
    SlaEvent,
    Ticket,
    TicketSla,
    User,
    UserRole,
)
from app.services.sla_scan import SlaScanSummary, scan_sla_deadlines_sync


class _ThreadSafeMailSender(InMemoryMailSender):
    def __init__(self) -> None:
        super().__init__()
        self._lock = Lock()

    def send(self, message: EmailMessage) -> None:
        with self._lock:
            super().send(message)


class _FailingMailSender:
    def send(self, message: EmailMessage) -> None:
        del message
        raise OSError("simulated smtp outage")


def _seed_users_for_sla(session: Session) -> dict[str, User]:
    roles = [
        Role(code=code, name=name, description=description)
        for code, (name, description) in BUILTIN_ROLE_DETAILS.items()
    ]
    session.add_all(roles)
    session.flush()
    role_map = {role.code: role for role in roles}

    emp = User(
        username="sla-emp",
        email="sla-emp@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech = User(
        username="sla-tech",
        email="sla-tech@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["technician"])],
    )
    admin = User(
        username="sla-admin",
        email="sla-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["admin"])],
    )
    inactive_admin = User(
        username="sla-admin-off",
        email="sla-admin-off@example.com",
        password_hash=hash_password("AdminPass2026!"),
        is_active=False,
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"]), UserRole(role=role_map["admin"])],
    )
    session.add_all([emp, tech, admin, inactive_admin])
    session.flush()
    return {"emp": emp, "tech": tech, "admin": admin, "inactive_admin": inactive_admin}


def test_mysql_concurrent_sla_scan_deduplicates_event_and_sends_single_email(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    """G-15: 两个并发同步扫描事务在真实 MySQL 8 上仅生成 1 条 SLA 事件并仅发送 1 封邮件。"""
    settings = mysql_test_settings.model_copy(
        update={"sync_database_url": mysql_test_settings.test_sync_database_url},
    )
    users = _seed_users_for_sla(sync_mysql_session)
    base_time = datetime(2026, 11, 25, 8, 0, 0)
    ticket = Ticket(
        submitted_by_id=users["emp"].id,
        assignee_id=users["tech"].id,
        ticket_type="fault",
        priority="urgent",
        status="assigned",
        title="并发 SLA 去重验证工单",
        description="验证双扫描器只发一次邮件",
        created_at=base_time,
        updated_at=base_time,
    )
    sync_mysql_session.add(ticket)
    sync_mysql_session.flush()
    sync_mysql_session.add(
        TicketSla(
            ticket_id=ticket.id,
            sla_rule_id=None,
            response_due_at=base_time + timedelta(minutes=15),
            resolution_due_at=base_time + timedelta(minutes=120),
            warning_before_minutes=5,
        ),
    )
    sync_mysql_session.commit()

    scan_now = base_time + timedelta(minutes=20)
    sender = _ThreadSafeMailSender()
    barrier = Barrier(2)

    def run_worker() -> SlaScanSummary:
        db = SyncDatabase.create(settings.sync_database_url.get_secret_value())
        try:
            with db.session_factory() as worker_session:
                barrier.wait()
                return scan_sla_deadlines_sync(
                    worker_session,
                    settings,
                    now=scan_now,
                    mail_sender=sender,
                )
        finally:
            db.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(run_worker)
        f2 = pool.submit(run_worker)
        s1 = f1.result()
        s2 = f2.result()

    assert s1.events_created + s2.events_created == 1
    assert s1.duplicates_skipped + s2.duplicates_skipped == 1
    assert s1.emails_sent + s2.emails_sent == 1
    assert len(sender.sent_messages) == 1
    assert set(sender.sent_messages[0].to_emails) == {
        "sla-admin@example.com",
        "sla-tech@example.com",
    }

    sync_mysql_session.expire_all()
    assert sync_mysql_session.scalar(select(func.count()).select_from(SlaEvent)) == 1
    assert sync_mysql_session.scalar(select(func.count()).select_from(Notification)) == 2


def test_sla_warning_breach_recipients_closed_skip_and_mail_failure_resilience(
    mysql_test_settings: Settings,
    sync_mysql_session: Session,
) -> None:
    """G-14 & G-16: 验证预警/超时、未分配仅通知管理员、关闭跳过及邮件失败不回滚。"""
    settings = mysql_test_settings.model_copy(
        update={"sync_database_url": mysql_test_settings.test_sync_database_url},
    )
    users = _seed_users_for_sla(sync_mysql_session)
    base_time = datetime(2026, 11, 25, 10, 0, 0)

    # 1) 未分配待受理工单 -> 只通知启用管理员，不通知停用管理员或无关技术员
    unassigned = Ticket(
        submitted_by_id=users["emp"].id,
        assignee_id=None,
        ticket_type="software",
        priority="high",
        status="pending_acceptance",
        title="未分配预警与超时工单",
        description="desc",
        created_at=base_time,
        updated_at=base_time,
    )
    # 2) 已关闭工单 -> 即使已过截止时间也不产生任何事件或邮件
    closed_ticket = Ticket(
        submitted_by_id=users["emp"].id,
        assignee_id=users["tech"].id,
        ticket_type="fault",
        priority="urgent",
        status="closed",
        title="已关闭工单应跳过扫描",
        description="desc",
        created_at=base_time,
        updated_at=base_time,
        closed_at=base_time + timedelta(minutes=5),
    )
    sync_mysql_session.add_all([unassigned, closed_ticket])
    sync_mysql_session.flush()
    sync_mysql_session.add_all(
        [
            TicketSla(
                ticket_id=unassigned.id,
                sla_rule_id=None,
                response_due_at=base_time + timedelta(minutes=30),
                resolution_due_at=base_time + timedelta(minutes=120),
                warning_before_minutes=10,
            ),
            TicketSla(
                ticket_id=closed_ticket.id,
                sla_rule_id=None,
                response_due_at=base_time + timedelta(minutes=10),
                resolution_due_at=base_time + timedelta(minutes=20),
                warning_before_minutes=5,
            ),
        ],
    )
    sync_mysql_session.commit()

    sender = InMemoryMailSender()

    # T+25m：命中 response warning（30 - 10 = 20 <= 25 < 30）
    warn_summary = scan_sla_deadlines_sync(
        sync_mysql_session,
        settings,
        now=base_time + timedelta(minutes=25),
        mail_sender=sender,
    )
    assert warn_summary.scanned_tickets == 1
    assert warn_summary.events_created == 1
    assert warn_summary.emails_sent == 1
    assert sender.sent_messages[0].to_emails == ("sla-admin@example.com",)
    assert "即将超时预警" in sender.sent_messages[0].subject

    # 同一时间重扫：去重跳过
    repeat_warn = scan_sla_deadlines_sync(
        sync_mysql_session,
        settings,
        now=base_time + timedelta(minutes=26),
        mail_sender=sender,
    )
    assert repeat_warn.events_created == 0
    assert repeat_warn.duplicates_skipped == 1

    # T+35m 且模拟 SMTP 故障：breached 事件和站内通知仍成功落库不回滚
    breach_summary = scan_sla_deadlines_sync(
        sync_mysql_session,
        settings,
        now=base_time + timedelta(minutes=35),
        mail_sender=_FailingMailSender(),
    )
    assert breach_summary.events_created == 1
    assert breach_summary.notifications_created == 1
    assert breach_summary.emails_sent == 0

    events = list(sync_mysql_session.scalars(select(SlaEvent).order_by(SlaEvent.id.asc())).all())
    assert [(e.ticket_id, e.sla_type, e.event_type) for e in events] == [
        (unassigned.id, "response", "warning"),
        (unassigned.id, "response", "breached"),
    ]
    assert datetime.now(UTC).tzinfo is not None
