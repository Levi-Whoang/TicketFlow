import { createIdempotencyKey, httpClient } from "@/api/client";
import type {
  AuditLogItem,
  CommentItem,
  CommentVisibility,
  LoginResponse,
  NotificationItem,
  NotificationListResponse,
  PaginatedResponse,
  PasswordChangeResponse,
  RoleCode,
  SlaRuleItem,
  TechnicianWorkloadItem,
  TicketDetail,
  TicketHistoryItem,
  TicketPriority,
  TicketStatistics,
  TicketStatus,
  TicketSummary,
  TicketType,
  UserInfo,
} from "@/api/types";

export const authApi = {
  async login(identifier: string, password: string): Promise<LoginResponse> {
    const { data } = await httpClient.post<LoginResponse>("/api/v1/auth/login", {
      identifier,
      password,
    });
    return data;
  },
  async me(): Promise<UserInfo> {
    const { data } = await httpClient.get<UserInfo>("/api/v1/auth/me");
    return data;
  },
  async changeInitialPassword(newPassword: string): Promise<PasswordChangeResponse> {
    const { data } = await httpClient.post<PasswordChangeResponse>(
      "/api/v1/auth/change-password",
      { new_password: newPassword },
    );
    return data;
  },
  async changePassword(oldPassword: string, newPassword: string): Promise<PasswordChangeResponse> {
    const { data } = await httpClient.post<PasswordChangeResponse>("/api/v1/auth/password", {
      old_password: oldPassword,
      new_password: newPassword,
    });
    return data;
  },
};

export interface TicketListQuery {
  page?: number;
  page_size?: number;
  status?: TicketStatus | "";
  ticket_type?: TicketType | "";
  priority?: TicketPriority | "";
  assignee_id?: number;
  created_from?: string;
  created_to?: string;
  keyword?: string;
  sort_by?: "created_at" | "updated_at" | "priority";
  sort_order?: "asc" | "desc";
}

function cleanParams<T extends object>(params: T): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      result[key] = value;
    }
  }
  return result;
}

export const ticketsApi = {
  async list(query: TicketListQuery = {}): Promise<PaginatedResponse<TicketSummary>> {
    const { data } = await httpClient.get<PaginatedResponse<TicketSummary>>("/api/v1/tickets", {
      params: cleanParams(query),
    });
    return data;
  },
  async listPool(query: TicketListQuery = {}): Promise<PaginatedResponse<TicketSummary>> {
    const { data } = await httpClient.get<PaginatedResponse<TicketSummary>>(
      "/api/v1/tickets/pool",
      { params: cleanParams(query) },
    );
    return data;
  },
  async detail(ticketId: number): Promise<TicketDetail> {
    const { data } = await httpClient.get<TicketDetail>(`/api/v1/tickets/${ticketId}`);
    return data;
  },
  async create(
    payload: {
      title: string;
      description: string;
      ticket_type: TicketType;
      priority: TicketPriority;
    },
    idempotencyKey = createIdempotencyKey("ticket"),
  ): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>("/api/v1/tickets", payload, {
      headers: { "Idempotency-Key": idempotencyKey },
    });
    return data;
  },
  async update(
    ticketId: number,
    payload: {
      title?: string;
      description?: string;
      ticket_type?: TicketType;
      priority?: TicketPriority;
    },
  ): Promise<TicketDetail> {
    const { data } = await httpClient.patch<TicketDetail>(`/api/v1/tickets/${ticketId}`, payload);
    return data;
  },
  async adjustPriority(
    ticketId: number,
    priority: TicketPriority,
    reason: string,
  ): Promise<TicketDetail> {
    const { data } = await httpClient.patch<TicketDetail>(`/api/v1/tickets/${ticketId}/priority`, {
      priority,
      reason,
    });
    return data;
  },
  async cancel(ticketId: number, reason?: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/cancel`, {
      reason: reason || null,
    });
    return data;
  },
  async reject(ticketId: number, reason: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/reject`, {
      reason,
    });
    return data;
  },
  async softDelete(ticketId: number, reason: string): Promise<void> {
    await httpClient.delete(`/api/v1/tickets/${ticketId}`, { data: { reason } });
  },
  async assign(ticketId: number, assigneeId: number, reason?: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/assign`, {
      assignee_id: assigneeId,
      reason: reason || null,
    });
    return data;
  },
  async claim(ticketId: number): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/claim`);
    return data;
  },
  async transfer(ticketId: number, assigneeId: number, reason?: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/transfer`, {
      assignee_id: assigneeId,
      reason: reason || null,
    });
    return data;
  },
  async start(ticketId: number): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/start`);
    return data;
  },
  async resolve(ticketId: number, summary: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/resolve`, {
      summary,
    });
    return data;
  },
  async close(ticketId: number, reason?: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/close`, {
      reason: reason || null,
    });
    return data;
  },
  async reopen(ticketId: number, reason: string): Promise<TicketDetail> {
    const { data } = await httpClient.post<TicketDetail>(`/api/v1/tickets/${ticketId}/reopen`, {
      reason,
    });
    return data;
  },
  async listComments(
    ticketId: number,
    page = 1,
    pageSize = 50,
  ): Promise<PaginatedResponse<CommentItem>> {
    const { data } = await httpClient.get<PaginatedResponse<CommentItem>>(
      `/api/v1/tickets/${ticketId}/comments`,
      { params: { page, page_size: pageSize } },
    );
    return data;
  },
  async addComment(
    ticketId: number,
    content: string,
    visibility: CommentVisibility,
  ): Promise<CommentItem> {
    const { data } = await httpClient.post<CommentItem>(`/api/v1/tickets/${ticketId}/comments`, {
      content,
      visibility,
    });
    return data;
  },
  async listHistory(
    ticketId: number,
    page = 1,
    pageSize = 50,
  ): Promise<PaginatedResponse<TicketHistoryItem>> {
    const { data } = await httpClient.get<PaginatedResponse<TicketHistoryItem>>(
      `/api/v1/tickets/${ticketId}/history`,
      { params: { page, page_size: pageSize } },
    );
    return data;
  },
};

export const notificationsApi = {
  async list(params: {
    page?: number;
    page_size?: number;
    is_read?: boolean;
  } = {}): Promise<NotificationListResponse> {
    const { data } = await httpClient.get<NotificationListResponse>("/api/v1/notifications", {
      params: cleanParams(params),
    });
    return data;
  },
  async markRead(notificationId: number): Promise<NotificationItem> {
    const { data } = await httpClient.patch<NotificationItem>(
      `/api/v1/notifications/${notificationId}/read`,
    );
    return data;
  },
  async markAllRead(): Promise<{ updated_count: number }> {
    const { data } = await httpClient.post<{ updated_count: number }>(
      "/api/v1/notifications/read-all",
    );
    return data;
  },
};

export const usersApi = {
  async list(page = 1, pageSize = 50): Promise<PaginatedResponse<UserInfo>> {
    const { data } = await httpClient.get<PaginatedResponse<UserInfo>>("/api/v1/users", {
      params: { page, page_size: pageSize },
    });
    return data;
  },
  async create(payload: {
    username: string;
    email: string;
    initial_password: string;
    role_code: "employee" | "technician";
  }): Promise<UserInfo> {
    const { data } = await httpClient.post<UserInfo>("/api/v1/users", payload);
    return data;
  },
  async setStatus(userId: number, isActive: boolean): Promise<UserInfo> {
    const { data } = await httpClient.patch<UserInfo>(`/api/v1/users/${userId}/status`, {
      is_active: isActive,
    });
    return data;
  },
  async setRoles(userId: number, roles: RoleCode[]): Promise<UserInfo> {
    const { data } = await httpClient.put<UserInfo>(`/api/v1/users/${userId}/roles`, { roles });
    return data;
  },
  async resetPassword(
    userId: number,
    temporaryPassword: string,
  ): Promise<PasswordChangeResponse> {
    const { data } = await httpClient.post<PasswordChangeResponse>(
      `/api/v1/users/${userId}/password-reset`,
      { temporary_password: temporaryPassword },
    );
    return data;
  },
};

export const slaRulesApi = {
  async list(page = 1, pageSize = 50): Promise<PaginatedResponse<SlaRuleItem>> {
    const { data } = await httpClient.get<PaginatedResponse<SlaRuleItem>>("/api/v1/sla-rules", {
      params: { page, page_size: pageSize },
    });
    return data;
  },
  async create(payload: {
    ticket_type: TicketType;
    priority: TicketPriority;
    response_minutes: number;
    resolution_minutes: number;
    warning_before_minutes: number;
    is_enabled: boolean;
  }): Promise<SlaRuleItem> {
    const { data } = await httpClient.post<SlaRuleItem>("/api/v1/sla-rules", payload);
    return data;
  },
  async update(
    ruleId: number,
    payload: {
      response_minutes?: number;
      resolution_minutes?: number;
      warning_before_minutes?: number;
      is_enabled?: boolean;
    },
  ): Promise<SlaRuleItem> {
    const { data } = await httpClient.patch<SlaRuleItem>(`/api/v1/sla-rules/${ruleId}`, payload);
    return data;
  },
};

export const statisticsApi = {
  async tickets(params: {
    ticket_type?: TicketType | "";
    priority?: TicketPriority | "";
    created_from?: string;
    created_to?: string;
  } = {}): Promise<{ data: TicketStatistics; cacheStatus: string }> {
    const resp = await httpClient.get<TicketStatistics>("/api/v1/statistics/tickets", {
      params: cleanParams(params),
    });
    return {
      data: resp.data,
      cacheStatus: String(resp.headers["x-cache"] ?? "MISS"),
    };
  },
  async technicians(params: {
    ticket_type?: TicketType | "";
    priority?: TicketPriority | "";
    created_from?: string;
    created_to?: string;
    include_inactive?: boolean;
  } = {}): Promise<{ items: TechnicianWorkloadItem[]; cacheStatus: string }> {
    const resp = await httpClient.get<{ items: TechnicianWorkloadItem[] }>(
      "/api/v1/statistics/technicians",
      { params: cleanParams(params) },
    );
    return {
      items: resp.data.items,
      cacheStatus: String(resp.headers["x-cache"] ?? "MISS"),
    };
  },
};

export const auditLogsApi = {
  async list(params: {
    page?: number;
    page_size?: number;
    ticket_id?: number;
    actor_id?: number;
    action?: string;
    created_from?: string;
    created_to?: string;
  } = {}): Promise<PaginatedResponse<AuditLogItem>> {
    const { data } = await httpClient.get<PaginatedResponse<AuditLogItem>>("/api/v1/audit-logs", {
      params: cleanParams(params),
    });
    return data;
  },
};
