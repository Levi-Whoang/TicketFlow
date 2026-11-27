"""工单状态流转矩阵与动作合法性唯一规则来源（对应 docs/state-machine.md）。"""

from dataclasses import dataclass
from enum import StrEnum

from app.core.exceptions import AuthorizationError, BusinessConflictError
from app.domain.tickets import (
    ACTIVE_TICKET_STATUSES,
    INTERNAL_NOTE_ALLOWED_STATUSES,
    TicketStatus,
)


class TicketAction(StrEnum):
    """状态机定义的全部 15 个工单业务动作。"""

    CREATE = "create"
    ASSIGN = "assign"
    CLAIM = "claim"
    TRANSFER = "transfer"
    START = "start"
    RESOLVE = "resolve"
    CONFIRM_CLOSE = "confirm_close"
    REOPEN = "reopen"
    CANCEL = "cancel"
    REJECT = "reject"
    EDIT = "edit"
    ADJUST_PRIORITY = "adjust_priority"
    ADD_PUBLIC_COMMENT = "add_public_comment"
    ADD_INTERNAL_NOTE = "add_internal_note"
    SOFT_DELETE = "soft_delete"


@dataclass(frozen=True, slots=True)
class ActionRule:
    """单个工单动作的状态前置与目标状态定义。"""

    action: TicketAction
    allowed_from_statuses: frozenset[str]
    target_status: str | None
    requires_unassigned: bool = False
    requires_assigned: bool = False


ACTION_RULES: dict[TicketAction, ActionRule] = {
    TicketAction.CREATE: ActionRule(
        action=TicketAction.CREATE,
        allowed_from_statuses=frozenset(),
        target_status=TicketStatus.PENDING_ACCEPTANCE.value,
        requires_unassigned=True,
    ),
    TicketAction.ASSIGN: ActionRule(
        action=TicketAction.ASSIGN,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_ACCEPTANCE.value}),
        target_status=TicketStatus.ASSIGNED.value,
        requires_unassigned=True,
    ),
    TicketAction.CLAIM: ActionRule(
        action=TicketAction.CLAIM,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_ACCEPTANCE.value}),
        target_status=TicketStatus.ASSIGNED.value,
        requires_unassigned=True,
    ),
    TicketAction.TRANSFER: ActionRule(
        action=TicketAction.TRANSFER,
        allowed_from_statuses=frozenset(
            {TicketStatus.ASSIGNED.value, TicketStatus.IN_PROGRESS.value},
        ),
        target_status=None,
        requires_assigned=True,
    ),
    TicketAction.START: ActionRule(
        action=TicketAction.START,
        allowed_from_statuses=frozenset({TicketStatus.ASSIGNED.value}),
        target_status=TicketStatus.IN_PROGRESS.value,
        requires_assigned=True,
    ),
    TicketAction.RESOLVE: ActionRule(
        action=TicketAction.RESOLVE,
        allowed_from_statuses=frozenset({TicketStatus.IN_PROGRESS.value}),
        target_status=TicketStatus.PENDING_CONFIRMATION.value,
        requires_assigned=True,
    ),
    TicketAction.CONFIRM_CLOSE: ActionRule(
        action=TicketAction.CONFIRM_CLOSE,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_CONFIRMATION.value}),
        target_status=TicketStatus.CLOSED.value,
    ),
    TicketAction.REOPEN: ActionRule(
        action=TicketAction.REOPEN,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_CONFIRMATION.value}),
        target_status=TicketStatus.IN_PROGRESS.value,
    ),
    TicketAction.CANCEL: ActionRule(
        action=TicketAction.CANCEL,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_ACCEPTANCE.value}),
        target_status=TicketStatus.CANCELLED.value,
        requires_unassigned=True,
    ),
    TicketAction.REJECT: ActionRule(
        action=TicketAction.REJECT,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_ACCEPTANCE.value}),
        target_status=TicketStatus.REJECTED.value,
        requires_unassigned=True,
    ),
    TicketAction.EDIT: ActionRule(
        action=TicketAction.EDIT,
        allowed_from_statuses=frozenset({TicketStatus.PENDING_ACCEPTANCE.value}),
        target_status=None,
        requires_unassigned=True,
    ),
    TicketAction.ADJUST_PRIORITY: ActionRule(
        action=TicketAction.ADJUST_PRIORITY,
        allowed_from_statuses=ACTIVE_TICKET_STATUSES,
        target_status=None,
    ),
    TicketAction.ADD_PUBLIC_COMMENT: ActionRule(
        action=TicketAction.ADD_PUBLIC_COMMENT,
        allowed_from_statuses=ACTIVE_TICKET_STATUSES,
        target_status=None,
    ),
    TicketAction.ADD_INTERNAL_NOTE: ActionRule(
        action=TicketAction.ADD_INTERNAL_NOTE,
        allowed_from_statuses=INTERNAL_NOTE_ALLOWED_STATUSES,
        target_status=None,
        requires_assigned=True,
    ),
    TicketAction.SOFT_DELETE: ActionRule(
        action=TicketAction.SOFT_DELETE,
        allowed_from_statuses=frozenset(s.value for s in TicketStatus),
        target_status=None,
    ),
}


def check_ticket_action_permission(
    action: TicketAction,
    *,
    actor_id: int,
    actor_roles: set[str],
    submitted_by_id: int,
    assignee_id: int | None,
) -> None:
    """统一校验动作所需的角色与所有权关系，不满足时抛出 403 AuthorizationError。"""
    is_admin = "admin" in actor_roles
    is_tech = "technician" in actor_roles
    is_submitter = submitted_by_id == actor_id
    is_current_assignee = is_tech and assignee_id == actor_id

    if action == TicketAction.CREATE:
        if "employee" not in actor_roles:
            raise AuthorizationError("仅具备员工基础角色的账号可创建工单")
        return

    if action in {
        TicketAction.ASSIGN,
        TicketAction.TRANSFER,
        TicketAction.REJECT,
        TicketAction.ADJUST_PRIORITY,
        TicketAction.SOFT_DELETE,
    }:
        if not is_admin:
            raise AuthorizationError()
        return

    if action == TicketAction.CLAIM:
        if not is_tech:
            raise AuthorizationError("仅技术人员可领取待受理工单")
        return

    if action in {TicketAction.START, TicketAction.RESOLVE}:
        if not is_current_assignee:
            raise AuthorizationError("仅工单当前负责的技术人员可执行该操作")
        return

    if action in {
        TicketAction.EDIT,
        TicketAction.CANCEL,
        TicketAction.CONFIRM_CLOSE,
        TicketAction.REOPEN,
    }:
        if "employee" not in actor_roles or not is_submitter:
            raise AuthorizationError("仅工单提交员工本人可执行该操作")
        return

    if action == TicketAction.ADD_INTERNAL_NOTE:
        if not (is_admin or is_current_assignee):
            raise AuthorizationError("仅当前处理人或管理员可添加内部备注")
        return

    if action == TicketAction.ADD_PUBLIC_COMMENT:
        if not (is_submitter or is_current_assignee or is_admin):
            raise AuthorizationError("当前角色无权向该工单添加回复")
        return


def resolve_next_status(
    action: TicketAction,
    *,
    current_status: str,
    assignee_id: int | None,
) -> str:
    """统一校验工单当前状态与处理人前置条件，不合法时抛出 409 BusinessConflictError。"""
    rule = ACTION_RULES[action]
    if current_status not in rule.allowed_from_statuses:
        raise BusinessConflictError("当前工单状态不允许执行该操作")
    if rule.requires_unassigned and assignee_id is not None:
        raise BusinessConflictError("工单已分配处理人，不允许执行该操作")
    if rule.requires_assigned and assignee_id is None:
        raise BusinessConflictError("工单尚未分配处理人，不允许执行该操作")
    return rule.target_status if rule.target_status is not None else current_status


def validate_ticket_action(
    action: TicketAction,
    *,
    actor_id: int,
    actor_roles: set[str],
    current_status: str,
    submitted_by_id: int,
    assignee_id: int | None,
) -> str:
    """先校验角色/所有权（403），再校验状态机转换规则（409），返回目标状态。"""
    check_ticket_action_permission(
        action,
        actor_id=actor_id,
        actor_roles=actor_roles,
        submitted_by_id=submitted_by_id,
        assignee_id=assignee_id,
    )
    return resolve_next_status(
        action,
        current_status=current_status,
        assignee_id=assignee_id,
    )
