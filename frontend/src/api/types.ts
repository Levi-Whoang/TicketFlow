export type RoleCode = "employee" | "technician" | "admin";

export type TicketType = "fault" | "software" | "permission";
export type TicketPriority = "low" | "medium" | "high" | "urgent";
export type TicketStatus =
  | "pending_acceptance"
  | "assigned"
  | "in_progress"
  | "pending_confirmation"
  | "closed"
  | "cancelled"
  | "rejected";

export type CommentVisibility = "public" | "internal";

export type NotificationType =
  | "ticket_assigned"
  | "ticket_claimed"
  | "ticket_transferred"
  | "ticket_commented"
  | "ticket_resolved"
  | "ticket_closed"
  | "ticket_reopened"
  | "sla_response_warning"
  | "sla_response_breached"
  | "sla_resolution_warning"
  | "sla_resolution_breached";

export interface Pagination {
  page: number;
  page_size: number;
  total: number;
  pages: number;
}

export interface PaginatedResponse<T> {
  items: T[];
  pagination: Pagination;
}

export interface ErrorDetail {
  field?: string;
  message?: string;
  type?: string;
  retry_after_seconds?: number;
}

export interface ApiErrorPayload {
  error: {
    code: string;
    message: string;
    details: ErrorDetail[];
  };
}

export interface LoginResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  must_change_password: boolean;
}

export interface PasswordChangeResponse {
  must_change_password: boolean;
  relogin_required: boolean;
}

export interface UserInfo {
  id: number;
  username: string;
  email: string;
  roles: RoleCode[];
  is_active: boolean;
  must_change_password: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface TicketUserSummary {
  id: number;
  username: string;
}

export interface TicketSlaSummary {
  response_due_at: string;
  resolution_due_at: string;
  warning_before_minutes: number;
  first_response_at: string | null;
  first_resolved_at: string | null;
}

export interface TicketSummary {
  id: number;
  title: string;
  ticket_type: TicketType;
  priority: TicketPriority;
  status: TicketStatus;
  submitted_by: TicketUserSummary;
  assignee: TicketUserSummary | null;
  created_at: string;
  updated_at: string;
}

export interface TicketDetail extends TicketSummary {
  description: string;
  assigned_at: string | null;
  first_response_at: string | null;
  first_resolved_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  rejected_at: string | null;
  reject_reason: string | null;
  sla: TicketSlaSummary | null;
}

export interface CommentItem {
  id: number;
  ticket_id: number;
  author: TicketUserSummary;
  visibility: CommentVisibility;
  content: string;
  created_at: string;
  updated_at: string;
}

export interface TicketHistoryItem {
  id: number;
  ticket_id: number;
  from_status: TicketStatus | null;
  to_status: TicketStatus;
  actor: TicketUserSummary;
  reason: string | null;
  created_at: string;
}

export interface NotificationItem {
  id: number;
  recipient_id: number;
  ticket_id: number;
  notification_type: NotificationType;
  title: string;
  content: string;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export interface NotificationListResponse extends PaginatedResponse<NotificationItem> {
  unread_count: number;
}

export interface SlaRuleItem {
  id: number;
  ticket_type: TicketType;
  priority: TicketPriority;
  response_minutes: number;
  resolution_minutes: number;
  warning_before_minutes: number;
  is_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface TicketStatistics {
  total_tickets: number;
  pending_acceptance_count: number;
  assigned_count: number;
  in_progress_count: number;
  pending_count: number;
  pending_confirmation_count: number;
  closed_count: number;
  cancelled_count: number;
  rejected_count: number;
  overdue_count: number;
  by_status: Record<TicketStatus, number>;
  by_type: Record<TicketType, number>;
  by_priority: Record<TicketPriority, number>;
  avg_first_response_seconds: number | null;
  avg_resolution_seconds: number | null;
  response_sla_total: number;
  response_sla_met: number;
  response_sla_compliance_rate: number | null;
  resolution_sla_total: number;
  resolution_sla_met: number;
  resolution_sla_compliance_rate: number | null;
  sla_evaluated_tickets: number;
  sla_met_tickets: number;
  sla_compliance_rate: number | null;
}

export interface TechnicianWorkloadItem {
  technician_id: number;
  username: string;
  email: string;
  is_active: boolean;
  assigned_count: number;
  in_progress_count: number;
  pending_confirmation_count: number;
  active_count: number;
  closed_count: number;
  total_assigned_count: number;
  overdue_count: number;
  avg_first_response_seconds: number | null;
  avg_resolution_seconds: number | null;
}

export interface AuditLogItem {
  id: number;
  actor_id: number | null;
  actor_username: string | null;
  ticket_id: number | null;
  action: string;
  entity_type: string;
  entity_id: number;
  before_data: Record<string, unknown> | null;
  after_data: Record<string, unknown> | null;
  reason: string | null;
  request_id: string | null;
  created_at: string;
}
