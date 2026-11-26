"""SLA 同步扫描、数据库唯一键并发去重、收件人解析与邮件发送服务（供 Celery 同步任务使用）。"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config import Settings
from app.domain.mail_templates import render_sla_alert_email
from app.domain.notifications import NotificationType
from app.domain.sla import SlaEventType, SlaType, evaluate_due_sla_events
from app.domain.tickets import ACTIVE_TICKET_STATUSES
from app.infrastructure.mail import EmailMessage, MailSender, create_mail_sender
from app.models import Notification, Role, SlaEvent, Ticket, TicketSla, User, UserRole

logger = logging.getLogger("ticketflow.sla")


@dataclass(frozen=True, slots=True)
class SlaScanSummary:
    """单次 SLA 扫描执行统计。"""

    scanned_tickets: int
    events_created: int
    notifications_created: int
    emails_sent: int
    duplicates_skipped: int


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _notification_type_for_sla(sla_type: SlaType, event_type: SlaEventType) -> NotificationType:
    mapping = {
        (SlaType.RESPONSE, SlaEventType.WARNING): NotificationType.SLA_RESPONSE_WARNING,
        (SlaType.RESPONSE, SlaEventType.BREACHED): NotificationType.SLA_RESPONSE_BREACHED,
        (SlaType.RESOLUTION, SlaEventType.WARNING): NotificationType.SLA_RESOLUTION_WARNING,
        (SlaType.RESOLUTION, SlaEventType.BREACHED): NotificationType.SLA_RESOLUTION_BREACHED,
    }
    return mapping[(sla_type, event_type)]


def _resolve_alert_recipients(session: Session, ticket: Ticket) -> list[User]:
    """G-14 收件人规则：有有效处理人时通知处理人与管理员，无处理人时仅通知启用管理员。"""
    admins = list(
        session.scalars(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.code == "admin", User.is_active.is_(True))
            .order_by(User.id.asc()),
        ).all(),
    )
    by_id: dict[int, User] = {u.id: u for u in admins}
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
    """扫描所有未关闭未删除工单的 SLA 快照，以数据库唯一约束保证并发去重后创建通知并发送邮件。"""
    reference_now = now if now is not None else _utc_now_naive()
    if reference_now.tzinfo is not None:
        reference_now = reference_now.astimezone(UTC).replace(tzinfo=None)

    sender = mail_sender if mail_sender is not None else create_mail_sender(settings)

    rows = list(
        session.execute(
            select(Ticket, TicketSla)
            .join(TicketSla, TicketSla.ticket_id == Ticket.id)
            .options(selectinload(Ticket.assignee))
            .where(
                Ticket.deleted_at.is_(None),
                Ticket.status.in_(ACTIVE_TICKET_STATUSES),
            )
            .order_by(Ticket.id.asc()),
        ).all(),
    )

    events_created = 0
    notifications_created = 0
    emails_sent = 0
    duplicates_skipped = 0

    for ticket, ticket_sla in rows:
        candidates = evaluate_due_sla_events(
            now=reference_now,
            response_due_at=ticket_sla.response_due_at,
            resolution_due_at=ticket_sla.resolution_due_at,
            warning_before_minutes=ticket_sla.warning_before_minutes,
            first_response_at=ticket_sla.first_response_at,
            first_resolved_at=ticket_sla.first_resolved_at,
        )
        if not candidates:
            continue

        recipients = _resolve_alert_recipients(session, ticket)
        assignee_username = ticket.assignee.username if ticket.assignee is not None else None

        for candidate in candidates:
            subject, body_text = render_sla_alert_email(
                ticket_id=ticket.id,
                ticket_title=ticket.title,
                ticket_status=ticket.status,
                sla_type=candidate.sla_type,
                event_type=candidate.event_type,
                deadline_at=candidate.deadline_at,
                assignee_username=assignee_username,
            )
            notif_type = _notification_type_for_sla(candidate.sla_type, candidate.event_type)

            # 每条 SLA 事件使用独立数据库事务尝试写入唯一键，并发竞争仅一个事务成功
            try:
                session.add(
                    SlaEvent(
                        ticket_sla_id=ticket_sla.id,
                        ticket_id=ticket.id,
                        sla_type=candidate.sla_type.value,
                        event_type=candidate.event_type.value,
                        deadline_at=candidate.deadline_at,
                    ),
                )
                session.flush()

                for recipient in recipients:
                    session.add(
                        Notification(
                            recipient_id=recipient.id,
                            ticket_id=ticket.id,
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
                duplicates_skipped += 1
                continue

            events_created += 1
            notifications_created += len(recipients)

            to_emails = tuple(r.email for r in recipients if r.email)
            if to_emails:
                try:
                    sender.send(
                        EmailMessage(
                            to_emails=to_emails,
                            subject=subject,
                            body_text=body_text,
                            from_email=settings.smtp_from_email,
                        ),
                    )
                    emails_sent += 1
                except Exception:
                    logger.exception(
                        "SLA 提醒邮件发送失败（已提交数据库事件与站内通知不回滚）",
                        extra={"ticket_id": ticket.id},
                    )

    return SlaScanSummary(
        scanned_tickets=len(rows),
        events_created=events_created,
        notifications_created=notifications_created,
        emails_sent=emails_sent,
        duplicates_skipped=duplicates_skipped,
    )
