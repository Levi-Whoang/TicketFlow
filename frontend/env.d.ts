/// <reference types="vite/client" />

interface TicketFlowRuntimeConfig {
  apiBaseUrl?: string;
}

interface Window {
  __TICKETFLOW_CONFIG__?: TicketFlowRuntimeConfig;
}

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
