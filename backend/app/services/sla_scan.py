"""SLA 同步扫描、数据库唯一键并发去重、收件人解析与异步邮件投递服务（供 Celery 同步任务使用）。"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config import Settings
from app.domain.mail_templates import render_sla_alert_email
from app.domain.notifications import NotificationType
from app.domain.sla import SlaEventType, SlaType, evaluate_due_sla_events
from app.domain.tickets import TicketStatus
from app.infrastructure.mail import EmailMessage, MailSender
from app.models import Notification, Role, SlaEvent, Ticket, TicketSla, User, UserRole
from app.tasks.celery_app import send_email_notification_sync

logger = logging.getLogger("ticketflow.sla")

_SLA_SCAN_STATUSES: tuple[str, ...] = (
    TicketStatus.PENDING_ACCEPTANCE.value,
    TicketStatus.ASSIGNED.value,
    TicketStatus.IN_PROGRESS.value,
)


@dataclass(frozen=True, slots=True)
class SlaScanSummary:
    """单次 SLA 扫描执行统计。"""

    scanned_tickets: int
    events_created: int
    notifications_created: int
    emails_sent: int
    duplicates_skipped: int


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _notification_type_for_sla(sla_type: SlaType, event_type: SlaEventType) -> NotificationType:
    mapping = {
        (SlaType.RESPONSE, SlaEventType.WARNING): NotificationType.SLA_RESPONSE_WARNING,
        (SlaType.RESPONSE, SlaEventType.BREACHED): NotificationType.SLA_RESPONSE_BREACHED,
        (SlaType.RESOLUTION, SlaEventType.WARNING): NotificationType.SLA_RESOLUTION_WARNING,
        (SlaType.RESOLUTION, SlaEventType.BREACHED): NotificationType.SLA_RESOLUTION_BREACHED,
    }
    return mapping[(sla_type, event_type)]


def _load_active_admins(session: Session) -> list[User]:
    """单次查询全部启用管理员，避免扫描循环内 N+1 查询。"""
    return list(
        session.scalars(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.code == "admin", User.is_active.is_(True))
            .order_by(User.id.asc()),
        ).all(),
    )


def _resolve_alert_recipients(active_admins: list[User], ticket: Ticket) -> list[User]:
    """G-14 收件人规则：有有效处理人时通知处理人与管理员，无处理人时仅通知启用管理员。"""
    by_id: dict[int, User] = {u.id: u for u in active_admins}
    if ticket.assignee is not None and ticket.assignee.is_active:
        by_id[ticket.assignee.id] = ticket.assignee
    return [by_id[uid] for uid in sorted(by_id)]


def scan_sla_deadlines_sync(
    session: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
    mail_sender: MailSender | None = None,
) -> SlaScanSummary:
    """扫描未解决活动工单的 SLA 快照，预检去重 + 唯一键兜底后写入通知并异步派发邮件。"""
    reference_now = now if now is not None else _utc_now_naive()
    if reference_now.tzinfo is not None:
        reference_now = reference_now.astimezone(UTC).replace(tzinfo=None)

    rows = list(
        session.execute(
            select(Ticket, TicketSla)
            .join(TicketSla, TicketSla.ticket_id == Ticket.id)
            .options(selectinload(Ticket.assignee))
            .where(
                Ticket.deleted_at.is_(None),
                Ticket.status.in_(_SLA_SCAN_STATUSES),
                or_(
                    TicketSla.first_response_at.is_(None),
                    TicketSla.first_resolved_at.is_(None),
                ),
            )
            .order_by(Ticket.id.asc()),
        ).all(),
    )

    if not rows:
        return SlaScanSummary(
            scanned_tickets=0,
            events_created=0,
            notifications_created=0,
            emails_sent=0,
            duplicates_skipped=0,
        )

    ticket_ids = [ticket.id for ticket, _sla in rows]
    existing_event_keys: set[tuple[int, str, str]] = {
        (int(row[0]), str(row[1]), str(row[2]))
        for row in session.execute(
            select(SlaEvent.ticket_id, SlaEvent.sla_type, SlaEvent.event_type).where(
                SlaEvent.ticket_id.in_(ticket_ids),
            ),
        ).all()
    }
    active_admins = _load_active_admins(session)

    # 先提取需要使用的标量数据，避免单条事件提交/回滚后触发 ORM 懒加载风暴
    work_items: list[
        tuple[
            int,
            int,
            str,
            str,
            datetime,
            datetime,
            int,
            datetime | None,
            datetime | None,
            str | None,
            list[tuple[int, str]],
        ]
    ] = []
    for ticket, ticket_sla in rows:
        recipients = _resolve_alert_recipients(active_admins, ticket)
        recipient_pairs = [(r.id, r.email) for r in recipients]
        assignee_username = ticket.assignee.username if ticket.assignee is not None else None
        work_items.append(
            (
                ticket.id,
                ticket_sla.id,
                ticket.title,
                ticket.status,
                ticket_sla.response_due_at,
                ticket_sla.resolution_due_at,
                ticket_sla.warning_before_minutes,
                ticket_sla.first_response_at,
                ticket_sla.first_resolved_at,
                assignee_username,
                recipient_pairs,
            ),
        )

    events_created = 0
    notifications_created = 0
    emails_sent = 0
    duplicates_skipped = 0

    for (
        ticket_id,
        ticket_sla_id,
        ticket_title,
        ticket_status,
        response_due_at,
        resolution_due_at,
        warning_before_minutes,
        first_response_at,
        first_resolved_at,
        assignee_username,
        recipient_pairs,
    ) in work_items:
        candidates = evaluate_due_sla_events(
            now=reference_now,
            response_due_at=response_due_at,
            resolution_due_at=resolution_due_at,
            warning_before_minutes=warning_before_minutes,
            first_response_at=first_response_at,
            first_resolved_at=first_resolved_at,
        )
        if not candidates:
            continue

        for candidate in candidates:
            event_key = (ticket_id, candidate.sla_type.value, candidate.event_type.value)
            if event_key in existing_event_keys:
                duplicates_skipped += 1
                continue

            subject, body_text = render_sla_alert_email(
                ticket_id=ticket_id,
                ticket_title=ticket_title,
                ticket_status=ticket_status,
                sla_type=candidate.sla_type,
                event_type=candidate.event_type,
                deadline_at=candidate.deadline_at,
                assignee_username=assignee_username,
            )
            notif_type = _notification_type_for_sla(candidate.sla_type, candidate.event_type)

            try:
                session.add(
                    SlaEvent(
                        ticket_sla_id=ticket_sla_id,
                        ticket_id=ticket_id,
                        sla_type=candidate.sla_type.value,
                        event_type=candidate.event_type.value,
                        deadline_at=candidate.deadline_at,
                    ),
                )
                session.flush()

                for recipient_id, _recipient_email in recipient_pairs:
                    session.add(
                        Notification(
                            recipient_id=recipient_id,
                            ticket_id=ticket_id,
                            notification_type=notif_type.value,
                            title=subject[:200],
                            content=body_text,
                            is_read=False,
                            read_at=None,
                        ),
                    )
                session.commit()
            except IntegrityError:
                session.rollback()
                existing_event_keys.add(event_key)
                duplicates_skipped += 1
                continue

            existing_event_keys.add(event_key)
            events_created += 1
            notifications_created += len(recipient_pairs)

            to_emails = [email for _uid, email in recipient_pairs if email]
            if to_emails:
                if mail_sender is not None:
                    try:
                        mail_sender.send(
                            EmailMessage(
                                to_emails=tuple(to_emails),
                                subject=subject,
                                body_text=body_text,
                                from_email=settings.smtp_from_email,
                            ),
                        )
                        emails_sent += 1
                    except Exception:
                        logger.exception(
                            "SLA 提醒邮件发送失败（已提交数据库事件与站内通知不回滚）",
                            extra={"ticket_id": ticket_id},
                        )
                else:
                    # 生产路径统一投递至支持自动重试的 Celery 邮件任务，避免同步 SMTP 丢信与阻塞
                    if send_email_notification_sync(
                        to_emails=to_emails,
                        subject=subject,
                        body_text=body_text,
                    ):
                        emails_sent += 1

    return SlaScanSummary(
        scanned_tickets=len(rows),
        events_created=events_created,
        notifications_created=notifications_created,
        emails_sent=emails_sent,
        duplicates_skipped=duplicates_skipped,
    )
