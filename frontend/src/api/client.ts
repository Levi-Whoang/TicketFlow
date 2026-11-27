import axios, { AxiosError, type AxiosResponse } from "axios";
import type { ApiErrorPayload, ErrorDetail } from "@/api/types";

export const TOKEN_STORAGE_KEY = "ticketflow_access_token";
export const MUST_CHANGE_PASSWORD_KEY = "ticketflow_must_change_password";

export function resolveApiBaseUrl(): string {
  const cfg = window.__TICKETFLOW_CONFIG__;
  if (cfg && Object.prototype.hasOwnProperty.call(cfg, "apiBaseUrl")) {
    return (cfg.apiBaseUrl ?? "").replace(/\/+$/, "");
  }
  const envUrl = import.meta.env.VITE_API_BASE_URL;
  if (envUrl !== undefined && envUrl !== "") {
    return envUrl.replace(/\/+$/, "");
  }
  return "http://127.0.0.1:8765";
}

export class ApiClientError extends Error {
  status: number;
  code: string;
  details: ErrorDetail[];
  requestId: string | null;
  retryAfter: number | null;

  constructor(options: {
    message: string;
    status: number;
    code: string;
    details?: ErrorDetail[];
    requestId?: string | null;
    retryAfter?: number | null;
  }) {
    super(options.message);
    this.name = "ApiClientError";
    this.status = options.status;
    this.code = options.code;
    this.details = options.details ?? [];
    this.requestId = options.requestId ?? null;
    this.retryAfter = options.retryAfter ?? null;
  }
}

type UnauthorizedHandler = () => void;
type ForbiddenHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;
let forbiddenHandler: ForbiddenHandler | null = null;

export function registerUnauthorizedHandler(handler: UnauthorizedHandler): void {
  unauthorizedHandler = handler;
}

export function registerForbiddenHandler(handler: ForbiddenHandler): void {
  forbiddenHandler = handler;
}

export const httpClient = axios.create({
  baseURL: resolveApiBaseUrl(),
  timeout: 15000,
  headers: {
    Accept: "application/json",
    "Content-Type": "application/json",
  },
});

httpClient.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (token) {
    config.headers.set("Authorization", `Bearer ${token}`);
  }
  return config;
});

function parseRetryAfter(response?: AxiosResponse): number | null {
  const raw = response?.headers?.["retry-after"];
  if (!raw) return null;
  const parsed = Number.parseInt(String(raw), 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

function normalizeAxiosError(error: AxiosError<ApiErrorPayload>): ApiClientError {
  if (!error.response) {
    return new ApiClientError({
      status: 0,
      code: "NETWORK_ERROR",
      message: "无法连接后端服务，请检查网络或确认 API 已启动。",
    });
  }

  const { status, data, headers } = error.response;
  const requestId = headers?.["x-request-id"] ? String(headers["x-request-id"]) : null;
  const retryAfter = parseRetryAfter(error.response);
  const backendError = data?.error;
  const code = backendError?.code ?? `HTTP_${status}`;
  const details = backendError?.details ?? [];

  let message = backendError?.message ?? "请求处理失败";
  if (status === 429) {
    message = retryAfter
      ? `请求过于频繁，请在 ${retryAfter} 秒后重试`
      : "请求过于频繁，请稍后重试";
  } else if (status === 422 && details.length > 0) {
    const first = details[0];
    if (first?.message) {
      message = first.field ? `${first.field}: ${first.message}` : first.message;
    }
  } else if (status === 401) {
    const path = error.config?.url ?? "";
    const isAuthSubmit = path.includes("/auth/login") || path.includes("/auth/password");
    if (!isAuthSubmit && unauthorizedHandler) {
      unauthorizedHandler();
    }
  } else if (status === 403) {
    const path = error.config?.url ?? "";
    if (!path.includes("/auth/me") && forbiddenHandler) {
      forbiddenHandler();
    }
  }

  return new ApiClientError({
    status,
    code,
    message,
    details,
    requestId,
    retryAfter,
  });
}

httpClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiErrorPayload>) => Promise.reject(normalizeAxiosError(error)),
);

export function createIdempotencyKey(prefix = "tf"): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  const randomPart = Math.random().toString(36).slice(2, 12);
  return `${prefix}-${Date.now()}-${randomPart}`;
}

export function extractErrorMessage(err: unknown): string {
  if (err instanceof ApiClientError) {
    return err.message;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "操作失败，请稍后重试";
}

export function extractRequestId(err: unknown): string | null {
  return err instanceof ApiClientError ? err.requestId : null;
}
