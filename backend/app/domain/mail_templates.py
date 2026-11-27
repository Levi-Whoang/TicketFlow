"""通知与 SLA 预警/超时纯文本邮件模板渲染（无外部框架依赖）。"""

from datetime import UTC, datetime

from app.domain.sla import SlaEventType, SlaType


def _fmt_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    else:
        value = value.astimezone(UTC)
    return value.isoformat().replace("+00:00", "Z")


def render_ticket_event_email(
    *,
    event_kind: str,
    ticket_id: int,
    ticket_title: str,
    actor_username: str,
    detail: str | None = None,
) -> tuple[str, str]:
    """渲染分配、转派、解决、重新打开等业务通知邮件的主题与正文。"""
    labels = {
        "assigned": ("工单已分配给您", "管理员已将工单分配给您处理。"),
        "claimed": ("您的工单已被技术人员领取", "技术人员已主动领取您的工单，将尽快为您处理。"),
        "transferred": ("工单已转派给您", "管理员已将工单转派给您继续处理。"),
        "commented": ("工单有新的公开回复", "工单新增一条公开回复，请登录系统查看进展。"),
        "resolved": (
            "您的工单已标记解决，请确认",
            "技术人员已标记该工单解决，请尽快确认关闭或重新打开。",
        ),
        "closed": (
            "工单已被员工确认关闭",
            "提交员工已确认处理结果并关闭该工单，感谢您的支持。",
        ),
        "reopened": (
            "工单已被员工重新打开",
            "提交员工不认可原处理结果并重新打开了工单，请继续跟进。",
        ),
    }
    subject_prefix, intro = labels.get(
        event_kind,
        ("工单状态更新通知", "工单状态已发生变更。"),
    )
    subject = f"[TicketFlow] {subject_prefix} #{ticket_id}: {ticket_title}"
    lines = [
        intro,
        "",
        f"工单编号：#{ticket_id}",
        f"工单标题：{ticket_title}",
        f"操作人：{actor_username}",
    ]
    if detail:
        lines.append(f"说明/原因：{detail}")
    return subject, "\n".join(lines)


def render_sla_alert_email(
    *,
    ticket_id: int,
    ticket_title: str,
    ticket_status: str,
    sla_type: SlaType,
    event_type: SlaEventType,
    deadline_at: datetime,
    assignee_username: str | None,
) -> tuple[str, str]:
    """渲染 SLA 即将超时预警与已超时违约邮件的主题与正文。"""
    sla_label = "首次响应 SLA" if sla_type == SlaType.RESPONSE else "解决时限 SLA"
    level_label = "即将超时预警" if event_type == SlaEventType.WARNING else "已超时违约"
    subject = f"[TicketFlow][SLA {level_label}] 工单 #{ticket_id} {sla_label}: {ticket_title}"
    assignee_text = assignee_username if assignee_username else "未分配（待受理）"
    lines = [
        f"工单 #{ticket_id} 触发了 {sla_label}{level_label}，请及时关注并处理。",
        "",
        f"工单编号：#{ticket_id}",
        f"工单标题：{ticket_title}",
        f"当前状态：{ticket_status}",
        f"当前处理人：{assignee_text}",
        f"SLA 类型：{sla_label}",
        f"截止时间（UTC）：{_fmt_utc(deadline_at)}",
    ]
    return subject, "\n".join(lines)
