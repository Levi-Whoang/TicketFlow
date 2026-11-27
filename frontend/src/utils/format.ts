import type {
  NotificationType,
  RoleCode,
  TicketPriority,
  TicketStatus,
  TicketType,
} from "@/api/types";

export const STATUS_META: Record<
  TicketStatus,
  { label: string; tagType: "info" | "warning" | "primary" | "success" | "danger" }
> = {
  pending_acceptance: { label: "待受理", tagType: "warning" },
  assigned: { label: "已分配", tagType: "primary" },
  in_progress: { label: "处理中", tagType: "primary" },
  pending_confirmation: { label: "待确认", tagType: "warning" },
  closed: { label: "已关闭", tagType: "success" },
  cancelled: { label: "已取消", tagType: "info" },
  rejected: { label: "已拒绝", tagType: "danger" },
};

export const PRIORITY_META: Record<
  TicketPriority,
  { label: string; tagType: "info" | "primary" | "warning" | "danger" }
> = {
  low: { label: "低", tagType: "info" },
  medium: { label: "中", tagType: "primary" },
  high: { label: "高", tagType: "warning" },
  urgent: { label: "紧急", tagType: "danger" },
};

export const TYPE_LABELS: Record<TicketType, string> = {
  fault: "故障报修",
  software: "软件申请",
  permission: "权限申请",
};

export const ROLE_LABELS: Record<RoleCode, string> = {
  employee: "员工",
  technician: "技术人员",
  admin: "管理员",
};

export const NOTIFICATION_LABELS: Record<NotificationType, string> = {
  ticket_assigned: "工单分配",
  ticket_claimed: "工单领取",
  ticket_transferred: "工单转派",
  ticket_commented: "公开回复",
  ticket_resolved: "工单待确认",
  ticket_closed: "工单已关闭",
  ticket_reopened: "工单重开",
  sla_response_warning: "响应 SLA 预警",
  sla_response_breached: "响应 SLA 超时",
  sla_resolution_warning: "解决 SLA 预警",
  sla_resolution_breached: "解决 SLA 超时",
};

export function getNotificationLabel(type: string): string {
  return NOTIFICATION_LABELS[type as NotificationType] ?? type;
}

export const AUDIT_ACTION_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "ticket.created", label: "创建工单" },
  { value: "ticket.updated", label: "编辑工单" },
  { value: "ticket.assigned", label: "分配工单" },
  { value: "ticket.claimed", label: "领取工单" },
  { value: "ticket.transferred", label: "转派工单" },
  { value: "ticket.started", label: "开始处理" },
  { value: "ticket.resolved", label: "标记已解决" },
  { value: "ticket.closed", label: "确认关闭" },
  { value: "ticket.reopened", label: "重新打开" },
  { value: "ticket.cancelled", label: "取消工单" },
  { value: "ticket.rejected", label: "拒绝工单" },
  { value: "ticket.priority_changed", label: "调整优先级" },
  { value: "ticket.soft_deleted", label: "软删除" },
  { value: "ticket.comment_added", label: "公开回复" },
  { value: "ticket.internal_note_added", label: "内部备注" },
  { value: "user.created", label: "创建账号" },
  { value: "user.status_changed", label: "启停账号" },
  { value: "user.roles_updated", label: "变更角色" },
  { value: "user.password_reset", label: "重置密码" },
  { value: "sla_rule.created", label: "新增 SLA 规则" },
  { value: "sla_rule.updated", label: "修改 SLA 规则" },
];

export function formatLocalTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 60) return `${seconds} 秒`;
  const mins = Math.floor(seconds / 60);
  const remSec = seconds % 60;
  if (mins < 60) return `${mins} 分 ${remSec} 秒`;
  const hours = Math.floor(mins / 60);
  const remMin = mins % 60;
  return `${hours} 时 ${remMin} 分`;
}

export function formatRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return "—";
  return `${(rate * 100).toFixed(1)}%`;
}
