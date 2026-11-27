"""工单分配、待分配池、并发安全领取、处理、解决、关闭、重开与状态历史服务。"""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    AuthorizationError,
    BusinessConflictError,
    ResourceNotFoundError,
)
from app.domain.mail_templates import render_ticket_event_email
from app.domain.notifications import NotificationType
from app.domain.state_machine import (
    TicketAction,
    check_ticket_action_permission,
    validate_ticket_action,
)
from app.domain.tickets import CommentVisibility, TicketStatus, can_view_ticket
from app.domain.users import get_user_role_codes
from app.models import Comment, Role, Ticket, TicketSla, TicketStatusHistory, User, UserRole
from app.repositories.tickets import TicketListFilters, TicketRepository
from app.repositories.users import UserRepository
from app.services.audit import AuditAction, append_audit_log
from app.services.notifications import append_notification
from app.services.tickets import get_visible_ticket
from app.tasks.celery_app import send_email_notification_sync

logger = logging.getLogger("ticketflow.workflow")


async def _dispatch_email_best_effort(
    *,
    to_emails: list[str],
    subject: str,
    body_text: str,
) -> None:
    """在业务事务提交后通过线程池非阻塞投递邮件任务；Broker 异常绝不回滚已提交事务。"""
    if not to_emails:
        return
    await asyncio.to_thread(
        send_email_notification_sync,
        to_emails=to_emails,
        subject=subject,
        body_text=body_text,
    )


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


async def _ensure_valid_technician(session: AsyncSession, user_id: int) -> User:
    target = await UserRepository(session).get_user(user_id)
    if target is None or not target.is_active or "technician" not in get_user_role_codes(target):
        raise BusinessConflictError("目标用户不是启用状态的技术人员")
    return target


async def _load_active_admins(session: AsyncSession) -> list[User]:
    result = await session.scalars(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "admin", User.is_active.is_(True))
        .order_by(User.id.asc()),
    )
    return list(result.all())


async def _reload_or_fail(
    _session: AsyncSession,
    repository: TicketRepository,
    ticket_id: int,
) -> Ticket:
    repository.expire_ticket_state(ticket_id)
    reloaded = await repository.get_active_ticket(ticket_id)
    if reloaded is None:
        raise RuntimeError("工单流转提交后未能重新读取")
    return reloaded


async def list_pool_tickets(
    session: AsyncSession,
    actor: User,
    filters: TicketListFilters,
) -> tuple[list[Ticket], int]:
    """查询待分配池未受理工单（仅技术员与管理员可访问）。"""
    role_codes = get_user_role_codes(actor)
    if not (role_codes & {"technician", "admin"}):
        raise AuthorizationError()
    return await TicketRepository(session).list_pool_tickets(filters)


async def assign_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    assignee_id: int,
    reason: str | None = None,
    request_id: str | None = None,
) -> Ticket:
    """管理员将待受理工单原子分配给启用技术人员。"""
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.ASSIGN,
        actor_id=actor.id,
        actor_roles=role_codes,
        submitted_by_id=0,
        assignee_id=None,
    )
    repository = TicketRepository(session)
    ticket = await repository.get_active_ticket(ticket_id)
    if ticket is None:
        raise ResourceNotFoundError("工单不存在")

    next_status = validate_ticket_action(
        TicketAction.ASSIGN,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )
    target_tech = await _ensure_valid_technician(session, assignee_id)
    now = _utc_now_naive()
    subject, body_text = render_ticket_event_email(
        event_kind="assigned",
        ticket_id=ticket_id,
        ticket_title=ticket.title,
        actor_username=actor.username,
        detail=reason,
    )

    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=TicketStatus.PENDING_ACCEPTANCE.value,
            expected_assignee_id=None,
            check_assignee=True,
            values={
                "assignee_id": assignee_id,
                "status": next_status,
                "assigned_at": now,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            if await repository.get_active_ticket(ticket_id) is None:
                raise ResourceNotFoundError("工单不存在")
            raise BusinessConflictError("工单已被分配或状态已变化")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket_id,
                actor_id=actor.id,
                from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                to_status=next_status,
                reason=reason,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_ASSIGNED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": TicketStatus.PENDING_ACCEPTANCE.value, "assignee_id": None},
            after_data={"status": next_status, "assignee_id": assignee_id},
            reason=reason,
            request_id=request_id,
        )
        append_notification(
            session,
            recipient_id=assignee_id,
            ticket_id=ticket_id,
            notification_type=NotificationType.TICKET_ASSIGNED,
            title=subject,
            content=body_text,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    await _dispatch_email_best_effort(
        to_emails=[target_tech.email],
        subject=subject,
        body_text=body_text,
    )
    return await _reload_or_fail(session, repository, ticket_id)


async def claim_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    request_id: str | None = None,
) -> Ticket:
    """技术人员通过 MySQL 原子条件更新主动领取待受理工单（并发仅一人成功并通知提交人）。"""
    actor_id = actor.id
    actor_username = actor.username
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.CLAIM,
        actor_id=actor_id,
        actor_roles=role_codes,
        submitted_by_id=0,
        assignee_id=None,
    )
    repository = TicketRepository(session)
    existing = await repository.get_active_ticket(ticket_id)
    if existing is None or not can_view_ticket(
        status=existing.status,
        submitted_by_id=existing.submitted_by_id,
        assignee_id=existing.assignee_id,
        is_deleted=existing.deleted_at is not None,
        user_id=actor_id,
        role_codes=role_codes,
    ):
        raise ResourceNotFoundError("工单不存在")
    if existing.status != TicketStatus.PENDING_ACCEPTANCE.value or existing.assignee_id is not None:
        raise BusinessConflictError("工单已被他人领取或当前状态不可领取")

    now = _utc_now_naive()
    next_status = TicketStatus.ASSIGNED.value
    notify_email: str | None = None
    notify_subject = ""
    notify_body = ""
    ticket_title = existing.title
    submitter_id = existing.submitted_by_id
    submitter_active = existing.submitted_by is not None and existing.submitted_by.is_active
    submitter_email = existing.submitted_by.email if existing.submitted_by is not None else None

    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=TicketStatus.PENDING_ACCEPTANCE.value,
            expected_assignee_id=None,
            check_assignee=True,
            values={
                "assignee_id": actor_id,
                "status": next_status,
                "assigned_at": now,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            raise BusinessConflictError("工单已被他人领取或当前状态不可领取")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket_id,
                actor_id=actor_id,
                from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                to_status=next_status,
                reason=None,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor_id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_CLAIMED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": TicketStatus.PENDING_ACCEPTANCE.value, "assignee_id": None},
            after_data={"status": next_status, "assignee_id": actor_id},
            request_id=request_id,
        )
        if submitter_id != actor_id and submitter_active:
            notify_subject, notify_body = render_ticket_event_email(
                event_kind="claimed",
                ticket_id=ticket_id,
                ticket_title=ticket_title,
                actor_username=actor_username,
            )
            append_notification(
                session,
                recipient_id=submitter_id,
                ticket_id=ticket_id,
                notification_type=NotificationType.TICKET_CLAIMED,
                title=notify_subject,
                content=notify_body,
            )
            notify_email = submitter_email
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    if notify_email:
        await _dispatch_email_best_effort(
            to_emails=[notify_email],
            subject=notify_subject,
            body_text=notify_body,
        )
    return await _reload_or_fail(session, repository, ticket_id)


async def transfer_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    new_assignee_id: int,
    reason: str | None = None,
    request_id: str | None = None,
) -> Ticket:
    """管理员在已分配或处理中状态下转派处理人，保持原状态不变并写入审计。"""
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.TRANSFER,
        actor_id=actor.id,
        actor_roles=role_codes,
        submitted_by_id=0,
        assignee_id=None,
    )
    repository = TicketRepository(session)
    ticket = await repository.get_active_ticket(ticket_id)
    if ticket is None:
        raise ResourceNotFoundError("工单不存在")

    validate_ticket_action(
        TicketAction.TRANSFER,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )
    assert ticket.assignee_id is not None
    old_assignee_id = ticket.assignee_id
    old_status = ticket.status
    if new_assignee_id == old_assignee_id:
        raise BusinessConflictError("新处理人不能与当前处理人相同")
    target_tech = await _ensure_valid_technician(session, new_assignee_id)
    now = _utc_now_naive()
    subject, body_text = render_ticket_event_email(
        event_kind="transferred",
        ticket_id=ticket_id,
        ticket_title=ticket.title,
        actor_username=actor.username,
        detail=reason,
    )

    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=old_status,
            expected_assignee_id=old_assignee_id,
            check_assignee=True,
            values={
                "assignee_id": new_assignee_id,
                "assigned_at": now,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            raise BusinessConflictError("工单状态或处理人已变化，请刷新后重试")

        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_TRANSFERRED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": old_status, "assignee_id": old_assignee_id},
            after_data={"status": old_status, "assignee_id": new_assignee_id},
            reason=reason,
            request_id=request_id,
        )
        append_notification(
            session,
            recipient_id=new_assignee_id,
            ticket_id=ticket_id,
            notification_type=NotificationType.TICKET_TRANSFERRED,
            title=subject,
            content=body_text,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    await _dispatch_email_best_effort(
        to_emails=[target_tech.email],
        subject=subject,
        body_text=body_text,
    )
    return await _reload_or_fail(session, repository, ticket_id)


async def start_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    request_id: str | None = None,
) -> Ticket:
    """当前负责技术人员将已分配工单推进为处理中。"""
    repository = TicketRepository(session)
    ticket = await get_visible_ticket(session, actor, ticket_id)
    role_codes = get_user_role_codes(actor)
    next_status = validate_ticket_action(
        TicketAction.START,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )
    now = _utc_now_naive()
    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=TicketStatus.ASSIGNED.value,
            expected_assignee_id=actor.id,
            check_assignee=True,
            values={"status": next_status, "updated_at": now},
        )
        if not updated:
            await session.rollback()
            raise BusinessConflictError("工单状态或处理人已变化，无法开始处理")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket_id,
                actor_id=actor.id,
                from_status=TicketStatus.ASSIGNED.value,
                to_status=next_status,
                reason=None,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_STARTED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": TicketStatus.ASSIGNED.value},
            after_data={"status": next_status},
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    return await _reload_or_fail(session, repository, ticket_id)


async def resolve_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    summary: str,
    request_id: str | None = None,
) -> Ticket:
    """当前负责技术人员填写解决说明后将处理中工单标记为待确认。"""
    repository = TicketRepository(session)
    ticket = await get_visible_ticket(session, actor, ticket_id)
    role_codes = get_user_role_codes(actor)
    next_status = validate_ticket_action(
        TicketAction.RESOLVE,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )
    now = _utc_now_naive()
    first_resolved_at = ticket.first_resolved_at or now
    submitter_id = ticket.submitted_by_id
    submitter_email = ticket.submitted_by.email
    subject, body_text = render_ticket_event_email(
        event_kind="resolved",
        ticket_id=ticket_id,
        ticket_title=ticket.title,
        actor_username=actor.username,
        detail=summary,
    )
    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=TicketStatus.IN_PROGRESS.value,
            expected_assignee_id=actor.id,
            check_assignee=True,
            values={
                "status": next_status,
                "first_response_at": func.coalesce(Ticket.first_response_at, now),
                "resolved_at": now,
                "first_resolved_at": func.coalesce(Ticket.first_resolved_at, first_resolved_at),
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            raise BusinessConflictError("工单状态或处理人已变化，无法标记已解决")

        await session.execute(
            update(TicketSla)
            .where(
                TicketSla.ticket_id == ticket_id,
                TicketSla.first_response_at.is_(None),
            )
            .values(first_response_at=now)
            .execution_options(synchronize_session=False),
        )
        await session.execute(
            update(TicketSla)
            .where(
                TicketSla.ticket_id == ticket_id,
                TicketSla.first_resolved_at.is_(None),
            )
            .values(first_resolved_at=first_resolved_at)
            .execution_options(synchronize_session=False),
        )
        session.add(
            Comment(
                ticket_id=ticket_id,
                author_id=actor.id,
                visibility=CommentVisibility.PUBLIC.value,
                content=f"【解决说明】{summary}",
            ),
        )
        session.add(
            TicketStatusHistory(
                ticket_id=ticket_id,
                actor_id=actor.id,
                from_status=TicketStatus.IN_PROGRESS.value,
                to_status=next_status,
                reason=summary,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_RESOLVED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": TicketStatus.IN_PROGRESS.value},
            after_data={"status": next_status},
            reason=summary,
            request_id=request_id,
        )
        append_notification(
            session,
            recipient_id=submitter_id,
            ticket_id=ticket_id,
            notification_type=NotificationType.TICKET_RESOLVED,
            title=subject,
            content=body_text,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    await _dispatch_email_best_effort(
        to_emails=[submitter_email],
        subject=subject,
        body_text=body_text,
    )
    return await _reload_or_fail(session, repository, ticket_id)


async def close_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    reason: str | None = None,
    request_id: str | None = None,
) -> Ticket:
    """提交员工确认处理结果并关闭待确认工单，同时通知当前处理人。"""
    repository = TicketRepository(session)
    ticket = await get_visible_ticket(session, actor, ticket_id)
    role_codes = get_user_role_codes(actor)
    next_status = validate_ticket_action(
        TicketAction.CONFIRM_CLOSE,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )
    now = _utc_now_naive()
    notify_assignee_id = (
        ticket.assignee_id
        if ticket.assignee_id is not None
        and ticket.assignee_id != actor.id
        and ticket.assignee is not None
        and ticket.assignee.is_active
        else None
    )
    notify_assignee_email = (
        ticket.assignee.email
        if notify_assignee_id is not None and ticket.assignee is not None
        else None
    )
    subject, body_text = render_ticket_event_email(
        event_kind="closed",
        ticket_id=ticket_id,
        ticket_title=ticket.title,
        actor_username=actor.username,
        detail=reason,
    )
    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=TicketStatus.PENDING_CONFIRMATION.value,
            expected_assignee_id=None,
            check_assignee=False,
            values={"status": next_status, "closed_at": now, "updated_at": now},
        )
        if not updated:
            await session.rollback()
            raise BusinessConflictError("工单状态已变化，无法重复或越态确认关闭")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket_id,
                actor_id=actor.id,
                from_status=TicketStatus.PENDING_CONFIRMATION.value,
                to_status=next_status,
                reason=reason,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_CLOSED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": TicketStatus.PENDING_CONFIRMATION.value},
            after_data={"status": next_status},
            reason=reason,
            request_id=request_id,
        )
        if notify_assignee_id is not None:
            append_notification(
                session,
                recipient_id=notify_assignee_id,
                ticket_id=ticket_id,
                notification_type=NotificationType.TICKET_CLOSED,
                title=subject,
                content=body_text,
            )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    if notify_assignee_email:
        await _dispatch_email_best_effort(
            to_emails=[notify_assignee_email],
            subject=subject,
            body_text=body_text,
        )
    return await _reload_or_fail(session, repository, ticket_id)


async def reopen_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    reason: str,
    request_id: str | None = None,
) -> Ticket:
    """提交员工填写原因后重新打开待确认工单，退回处理中；原处理人已停用时兜底通知管理员。"""
    repository = TicketRepository(session)
    ticket = await get_visible_ticket(session, actor, ticket_id)
    role_codes = get_user_role_codes(actor)
    next_status = validate_ticket_action(
        TicketAction.REOPEN,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )
    now = _utc_now_naive()
    assignee_id = ticket.assignee_id
    notify_recipients: list[User] = []
    if ticket.assignee is not None and ticket.assignee.is_active:
        notify_recipients = [ticket.assignee]
    else:
        notify_recipients = await _load_active_admins(session)

    subject, body_text = render_ticket_event_email(
        event_kind="reopened",
        ticket_id=ticket_id,
        ticket_title=ticket.title,
        actor_username=actor.username,
        detail=reason,
    )
    try:
        updated = await repository.conditional_update_ticket(
            ticket_id,
            expected_status=TicketStatus.PENDING_CONFIRMATION.value,
            expected_assignee_id=None,
            check_assignee=False,
            values={"status": next_status, "updated_at": now},
        )
        if not updated:
            await session.rollback()
            raise BusinessConflictError("工单状态已变化，无法重新打开")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket_id,
                actor_id=actor.id,
                from_status=TicketStatus.PENDING_CONFIRMATION.value,
                to_status=next_status,
                reason=reason,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket_id,
            action=AuditAction.TICKET_REOPENED,
            entity_type="ticket",
            entity_id=ticket_id,
            before_data={"status": TicketStatus.PENDING_CONFIRMATION.value},
            after_data={"status": next_status, "assignee_id": assignee_id},
            reason=reason,
            request_id=request_id,
        )
        for recipient in notify_recipients:
            append_notification(
                session,
                recipient_id=recipient.id,
                ticket_id=ticket_id,
                notification_type=NotificationType.TICKET_REOPENED,
                title=subject,
                content=body_text,
            )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    recipient_emails = [r.email for r in notify_recipients if r.email]
    if recipient_emails:
        await _dispatch_email_best_effort(
            to_emails=recipient_emails,
            subject=subject,
            body_text=body_text,
        )
    return await _reload_or_fail(session, repository, ticket_id)


async def list_ticket_history(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    page: int,
    page_size: int,
) -> tuple[list[TicketStatusHistory], int]:
    """按可见权限分页查看工单完整状态变更历史。"""
    ticket = await get_visible_ticket(session, actor, ticket_id)
    return await TicketRepository(session).list_status_history(
        ticket.id,
        page=page,
        page_size=page_size,
    )
