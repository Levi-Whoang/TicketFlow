"""工单提交、查询、编辑、取消、拒绝、软删除与评论业务用例。"""

import asyncio
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    AuthorizationError,
    BusinessConflictError,
    ResourceNotFoundError,
)
from app.domain.idempotency import compute_canonical_request_hash, validate_idempotency_key
from app.domain.mail_templates import render_ticket_event_email
from app.domain.notifications import NotificationType
from app.domain.state_machine import (
    TicketAction,
    check_ticket_action_permission,
    validate_ticket_action,
)
from app.domain.tickets import (
    ACTIVE_TICKET_STATUSES,
    CommentVisibility,
    TicketPriority,
    TicketStatus,
    TicketType,
    can_view_internal_comments,
    can_view_ticket,
)
from app.domain.users import get_user_role_codes
from app.models import Comment, IdempotencyRecord, Ticket, TicketSla, TicketStatusHistory, User
from app.repositories.idempotency import IdempotencyRepository
from app.repositories.tickets import TicketListFilters, TicketRepository
from app.services.audit import AuditAction, append_audit_log
from app.services.notifications import append_notification
from app.services.sla import append_ticket_sla_snapshot
from app.tasks.celery_app import send_email_notification_sync


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _ticket_snapshot(ticket: Ticket) -> dict[str, Any]:
    return {
        "title": ticket.title,
        "description": ticket.description,
        "ticket_type": ticket.ticket_type,
        "priority": ticket.priority,
        "status": ticket.status,
        "submitted_by_id": ticket.submitted_by_id,
        "assignee_id": ticket.assignee_id,
    }


async def _reload_active_ticket(repository: TicketRepository, ticket_id: int) -> Ticket:
    repository.expire_ticket_state(ticket_id)
    reloaded = await repository.get_active_ticket(ticket_id)
    if reloaded is None:
        raise RuntimeError("工单提交后未能重新读取")
    return reloaded


@dataclass(frozen=True, slots=True)
class CreateTicketResult:
    """幂等建单结果，标明是否为重放响应。"""

    ticket: Ticket
    replayed: bool


def _is_mysql_deadlock(exc: OperationalError) -> bool:
    orig = getattr(exc, "orig", None)
    args = getattr(orig, "args", ())
    return bool(args and args[0] == 1213)


async def _resolve_existing_idempotency(
    ticket_repo: TicketRepository,
    existing: IdempotencyRecord,
    *,
    request_hash: str,
) -> CreateTicketResult:
    if not hmac.compare_digest(existing.request_hash, request_hash):
        raise BusinessConflictError("幂等键已被用于不同的工单创建请求")
    ticket = await ticket_repo.get_active_ticket(existing.response_resource_id)
    if ticket is None:
        raise BusinessConflictError(
            "该幂等键对应的历史请求已完成，请使用新的 Idempotency-Key 重新提交"
        )
    return CreateTicketResult(ticket=ticket, replayed=True)


async def create_ticket(
    session: AsyncSession,
    actor: User,
    *,
    title: str,
    description: str,
    ticket_type: TicketType,
    priority: TicketPriority,
    idempotency_key: str | None,
    idempotency_ttl_hours: int = 24,
    request_id: str | None = None,
) -> CreateTicketResult:
    """在单一事务内完成幂等校验、工单建单、初始状态历史、审计与幂等记录落库。"""
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.CREATE,
        actor_id=actor.id,
        actor_roles=role_codes,
        submitted_by_id=actor.id,
        assignee_id=None,
    )

    actor_id = actor.id
    validated_key = validate_idempotency_key(idempotency_key)
    request_hash = compute_canonical_request_hash(
        {
            "title": title,
            "description": description,
            "ticket_type": ticket_type.value,
            "priority": priority.value,
        },
    )

    ticket_repo = TicketRepository(session)
    idem_repo = IdempotencyRepository(session)

    ticket_id = 0
    for attempt in range(3):
        now = _utc_now_naive()
        existing = await idem_repo.get_by_user_and_key(actor_id, validated_key)
        if existing is not None and existing.expires_at > now:
            return await _resolve_existing_idempotency(
                ticket_repo,
                existing,
                request_hash=request_hash,
            )

        try:
            if existing is not None:
                await idem_repo.delete_expired_for_user_and_key(
                    actor_id,
                    validated_key,
                    now=now,
                )

            ticket = Ticket(
                submitted_by_id=actor_id,
                ticket_type=ticket_type.value,
                priority=priority.value,
                status=TicketStatus.PENDING_ACCEPTANCE.value,
                title=title,
                description=description,
            )
            session.add(ticket)
            await session.flush()
            ticket_id = ticket.id

            session.add(
                TicketStatusHistory(
                    ticket_id=ticket_id,
                    actor_id=actor_id,
                    from_status=None,
                    to_status=TicketStatus.PENDING_ACCEPTANCE.value,
                    reason=None,
                ),
            )
            append_audit_log(
                session,
                actor_id=actor_id,
                ticket_id=ticket_id,
                action=AuditAction.TICKET_CREATED,
                entity_type="ticket",
                entity_id=ticket_id,
                before_data=None,
                after_data=_ticket_snapshot(ticket),
                request_id=request_id,
            )
            session.add(
                IdempotencyRecord(
                    user_id=actor_id,
                    idempotency_key=validated_key,
                    request_hash=request_hash,
                    response_resource_type="ticket",
                    response_resource_id=ticket_id,
                    expires_at=now + timedelta(hours=idempotency_ttl_hours),
                ),
            )
            await append_ticket_sla_snapshot(
                session,
                ticket_id=ticket_id,
                ticket_type=ticket_type.value,
                priority=priority.value,
                created_at=now,
            )
            await session.commit()
            break
        except IntegrityError:
            await session.rollback()
            winner = await idem_repo.get_by_user_and_key(actor_id, validated_key)
            if winner is not None and winner.expires_at > _utc_now_naive():
                return await _resolve_existing_idempotency(
                    ticket_repo,
                    winner,
                    request_hash=request_hash,
                )
            if winner is not None and attempt < 2:
                continue
            raise
        except OperationalError as exc:
            await session.rollback()
            if _is_mysql_deadlock(exc) and attempt < 2:
                await asyncio.sleep(0.02 * (attempt + 1))
                continue
            raise
        except Exception:
            await session.rollback()
            raise

    created_ticket = await _reload_active_ticket(ticket_repo, ticket_id)
    return CreateTicketResult(ticket=created_ticket, replayed=False)


async def list_tickets(
    session: AsyncSession,
    actor: User,
    filters: TicketListFilters,
) -> tuple[list[Ticket], int]:
    """按当前用户多角色可见范围分页筛选与稳定排序工单。"""
    role_codes = get_user_role_codes(actor)
    if filters.assignee_id is not None and not (role_codes & {"admin", "technician"}):
        raise AuthorizationError("当前角色不能按处理人筛选工单")
    if (
        filters.assignee_id is not None
        and "admin" not in role_codes
        and filters.assignee_id != actor.id
    ):
        raise AuthorizationError("技术人员仅可按本人 ID 筛选负责工单")

    return await TicketRepository(session).list_visible_tickets(
        filters,
        user_id=actor.id,
        role_codes=role_codes,
    )


async def get_visible_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
) -> Ticket:
    """获取当前用户可见的未删除工单；不存在或不可见统一返回 404。"""
    ticket = await TicketRepository(session).get_active_ticket(ticket_id)
    if ticket is None:
        raise ResourceNotFoundError("工单不存在")

    role_codes = get_user_role_codes(actor)
    if not can_view_ticket(
        status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
        is_deleted=ticket.deleted_at is not None,
        user_id=actor.id,
        role_codes=role_codes,
    ):
        raise ResourceNotFoundError("工单不存在")
    return ticket


async def update_ticket_before_assignment(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    title: str | None = None,
    description: str | None = None,
    ticket_type: TicketType | None = None,
    priority: TicketPriority | None = None,
    request_id: str | None = None,
) -> Ticket:
    """提交员工在工单分配前原子修改标题、描述、类型或建议优先级。"""
    repository = TicketRepository(session)
    ticket = await get_visible_ticket(session, actor, ticket_id)
    validate_ticket_action(
        TicketAction.EDIT,
        actor_id=actor.id,
        actor_roles=get_user_role_codes(actor),
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )

    before = _ticket_snapshot(ticket)
    next_title = title if title is not None else ticket.title
    next_description = description if description is not None else ticket.description
    next_type = ticket_type.value if ticket_type is not None else ticket.ticket_type
    next_priority = priority.value if priority is not None else ticket.priority
    now = _utc_now_naive()
    after = {
        **before,
        "title": next_title,
        "description": next_description,
        "ticket_type": next_type,
        "priority": next_priority,
    }

    try:
        updated = await repository.conditional_update_ticket(
            ticket.id,
            expected_status=TicketStatus.PENDING_ACCEPTANCE.value,
            expected_assignee_id=None,
            check_assignee=True,
            values={
                "title": next_title,
                "description": next_description,
                "ticket_type": next_type,
                "priority": next_priority,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            if await repository.get_active_ticket(ticket_id) is None:
                raise ResourceNotFoundError("工单不存在")
            raise BusinessConflictError("工单状态已发生变化，无法编辑内容")

        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket.id,
            action=AuditAction.TICKET_UPDATED,
            entity_type="ticket",
            entity_id=ticket.id,
            before_data=before,
            after_data=after,
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    session.expire(ticket)
    return await _reload_active_ticket(repository, ticket_id)


async def adjust_ticket_priority(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    priority: TicketPriority,
    reason: str,
    request_id: str | None = None,
) -> Ticket:
    """管理员在活动状态下原子调整工单优先级并记录变更前后值与原因。"""
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.ADJUST_PRIORITY,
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
        TicketAction.ADJUST_PRIORITY,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )

    old_priority = ticket.priority
    now = _utc_now_naive()
    try:
        updated = await repository.conditional_update_ticket(
            ticket.id,
            expected_statuses=tuple(ACTIVE_TICKET_STATUSES),
            values={
                "priority": priority.value,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            if await repository.get_active_ticket(ticket_id) is None:
                raise ResourceNotFoundError("工单不存在")
            raise BusinessConflictError("终态工单不允许调整优先级")

        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket.id,
            action=AuditAction.TICKET_PRIORITY_CHANGED,
            entity_type="ticket",
            entity_id=ticket.id,
            before_data={"priority": old_priority},
            after_data={"priority": priority.value},
            reason=reason,
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    session.expire(ticket)
    return await _reload_active_ticket(repository, ticket_id)


async def cancel_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    reason: str | None = None,
    request_id: str | None = None,
) -> Ticket:
    """提交员工原子取消尚未分配的待受理工单。"""
    repository = TicketRepository(session)
    ticket = await get_visible_ticket(session, actor, ticket_id)
    validate_ticket_action(
        TicketAction.CANCEL,
        actor_id=actor.id,
        actor_roles=get_user_role_codes(actor),
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )

    now = _utc_now_naive()
    old_status = ticket.status
    try:
        updated = await repository.conditional_update_ticket(
            ticket.id,
            expected_status=TicketStatus.PENDING_ACCEPTANCE.value,
            expected_assignee_id=None,
            check_assignee=True,
            values={
                "status": TicketStatus.CANCELLED.value,
                "cancelled_at": now,
                "cancel_reason": reason,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            if await repository.get_active_ticket(ticket_id) is None:
                raise ResourceNotFoundError("工单不存在")
            raise BusinessConflictError("工单已被分配或状态已变化，无法取消")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket.id,
                actor_id=actor.id,
                from_status=old_status,
                to_status=TicketStatus.CANCELLED.value,
                reason=reason,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket.id,
            action=AuditAction.TICKET_CANCELLED,
            entity_type="ticket",
            entity_id=ticket.id,
            before_data={"status": old_status},
            after_data={"status": TicketStatus.CANCELLED.value},
            reason=reason,
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    session.expire(ticket)
    return await _reload_active_ticket(repository, ticket_id)


async def reject_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    reason: str,
    request_id: str | None = None,
) -> Ticket:
    """管理员原子拒绝未分配的待受理工单并记录原因。"""
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.REJECT,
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
        TicketAction.REJECT,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )

    now = _utc_now_naive()
    old_status = ticket.status
    try:
        updated = await repository.conditional_update_ticket(
            ticket.id,
            expected_status=TicketStatus.PENDING_ACCEPTANCE.value,
            expected_assignee_id=None,
            check_assignee=True,
            values={
                "status": TicketStatus.REJECTED.value,
                "rejected_at": now,
                "reject_reason": reason,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            if await repository.get_active_ticket(ticket_id) is None:
                raise ResourceNotFoundError("工单不存在")
            raise BusinessConflictError("工单已被分配或状态已变化，无法拒绝")

        session.add(
            TicketStatusHistory(
                ticket_id=ticket.id,
                actor_id=actor.id,
                from_status=old_status,
                to_status=TicketStatus.REJECTED.value,
                reason=reason,
            ),
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket.id,
            action=AuditAction.TICKET_REJECTED,
            entity_type="ticket",
            entity_id=ticket.id,
            before_data={"status": old_status},
            after_data={"status": TicketStatus.REJECTED.value, "reject_reason": reason},
            reason=reason,
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    session.expire(ticket)
    return await _reload_active_ticket(repository, ticket_id)


async def soft_delete_ticket(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    reason: str,
    request_id: str | None = None,
) -> None:
    """管理员原子软删除异常工单，保留业务状态并在审计中完整记录原数据与原因。"""
    role_codes = get_user_role_codes(actor)
    check_ticket_action_permission(
        TicketAction.SOFT_DELETE,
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
        TicketAction.SOFT_DELETE,
        actor_id=actor.id,
        actor_roles=role_codes,
        current_status=ticket.status,
        submitted_by_id=ticket.submitted_by_id,
        assignee_id=ticket.assignee_id,
    )

    now = _utc_now_naive()
    before = _ticket_snapshot(ticket)
    try:
        updated = await repository.conditional_update_ticket(
            ticket.id,
            values={
                "deleted_at": now,
                "deleted_by_id": actor.id,
                "delete_reason": reason,
                "updated_at": now,
            },
        )
        if not updated:
            await session.rollback()
            raise ResourceNotFoundError("工单不存在")

        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket.id,
            action=AuditAction.TICKET_SOFT_DELETED,
            entity_type="ticket",
            entity_id=ticket.id,
            before_data=before,
            after_data={
                "deleted_by_id": actor.id,
                "deleted_at": now.isoformat() + "Z",
            },
            reason=reason,
            request_id=request_id,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    session.expire(ticket)


async def list_ticket_comments(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    page: int,
    page_size: int,
) -> tuple[list[Comment], int]:
    """按工单可见性与内部备注权限分页查询评论。"""
    ticket = await get_visible_ticket(session, actor, ticket_id)
    role_codes = get_user_role_codes(actor)
    include_internal = can_view_internal_comments(
        assignee_id=ticket.assignee_id,
        user_id=actor.id,
        role_codes=role_codes,
    )
    return await TicketRepository(session).list_comments(
        ticket.id,
        include_internal=include_internal,
        page=page,
        page_size=page_size,
    )


async def add_ticket_comment(
    session: AsyncSession,
    actor: User,
    ticket_id: int,
    *,
    content: str,
    visibility: CommentVisibility,
    request_id: str | None = None,
) -> Comment:
    """在行锁保护下向活动状态工单添加员工可见回复或内部备注，并同步首次响应时间与通知。"""
    repository = TicketRepository(session)
    role_codes = get_user_role_codes(actor)
    comment_action = (
        TicketAction.ADD_INTERNAL_NOTE
        if visibility == CommentVisibility.INTERNAL
        else TicketAction.ADD_PUBLIC_COMMENT
    )

    email_targets: list[str] = []
    email_subject = ""
    email_body = ""
    comment_id = 0

    try:
        ticket = await repository.get_active_ticket_for_update(ticket_id)
        if ticket is None or not can_view_ticket(
            status=ticket.status,
            submitted_by_id=ticket.submitted_by_id,
            assignee_id=ticket.assignee_id,
            is_deleted=ticket.deleted_at is not None,
            user_id=actor.id,
            role_codes=role_codes,
        ):
            await session.rollback()
            raise ResourceNotFoundError("工单不存在")

        validate_ticket_action(
            comment_action,
            actor_id=actor.id,
            actor_roles=role_codes,
            current_status=ticket.status,
            submitted_by_id=ticket.submitted_by_id,
            assignee_id=ticket.assignee_id,
        )

        now = _utc_now_naive()
        is_current_assignee = "technician" in role_codes and ticket.assignee_id == actor.id
        record_first_response = (
            visibility == CommentVisibility.PUBLIC
            and is_current_assignee
            and ticket.first_response_at is None
        )

        comment = Comment(
            ticket_id=ticket.id,
            author_id=actor.id,
            visibility=visibility.value,
            content=content,
        )
        session.add(comment)
        await session.flush()

        await session.execute(
            update(Ticket)
            .where(Ticket.id == ticket.id)
            .values(updated_at=now)
            .execution_options(synchronize_session=False),
        )
        if record_first_response:
            await session.execute(
                update(Ticket)
                .where(Ticket.id == ticket.id, Ticket.first_response_at.is_(None))
                .values(first_response_at=now)
                .execution_options(synchronize_session=False),
            )
            await session.execute(
                update(TicketSla)
                .where(
                    TicketSla.ticket_id == ticket.id,
                    TicketSla.first_response_at.is_(None),
                )
                .values(first_response_at=now)
                .execution_options(synchronize_session=False),
            )

        audit_action = (
            AuditAction.TICKET_INTERNAL_NOTE_ADDED
            if visibility == CommentVisibility.INTERNAL
            else AuditAction.TICKET_COMMENT_ADDED
        )
        append_audit_log(
            session,
            actor_id=actor.id,
            ticket_id=ticket.id,
            action=audit_action,
            entity_type="comment",
            entity_id=comment.id,
            before_data=None,
            after_data={
                "ticket_id": ticket.id,
                "comment_id": comment.id,
                "visibility": visibility.value,
            },
            request_id=request_id,
        )

        # 公开回复通知对端参与方（提交人 / 启用状态当前处理人，排除操作者本人）
        if visibility == CommentVisibility.PUBLIC:
            recipients_by_id: dict[int, User] = {}
            if (
                ticket.submitted_by_id != actor.id
                and ticket.submitted_by is not None
                and ticket.submitted_by.is_active
            ):
                recipients_by_id[ticket.submitted_by.id] = ticket.submitted_by
            if (
                ticket.assignee_id is not None
                and ticket.assignee_id != actor.id
                and ticket.assignee is not None
                and ticket.assignee.is_active
            ):
                recipients_by_id[ticket.assignee.id] = ticket.assignee

            if recipients_by_id:
                email_subject, email_body = render_ticket_event_email(
                    event_kind="commented",
                    ticket_id=ticket.id,
                    ticket_title=ticket.title,
                    actor_username=actor.username,
                    detail=content[:200],
                )
                for recipient in recipients_by_id.values():
                    append_notification(
                        session,
                        recipient_id=recipient.id,
                        ticket_id=ticket.id,
                        notification_type=NotificationType.TICKET_COMMENTED,
                        title=email_subject,
                        content=email_body,
                    )
                    if recipient.email:
                        email_targets.append(recipient.email)

        comment_id = comment.id
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    repository.expire_ticket_state(ticket_id)

    if email_targets:
        await asyncio.to_thread(
            send_email_notification_sync,
            to_emails=email_targets,
            subject=email_subject,
            body_text=email_body,
        )

    saved = await repository.get_comment(comment_id)
    if saved is None:
        raise RuntimeError("评论提交后未能重新读取")
    return saved
