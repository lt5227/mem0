export const AUTH_ENDPOINTS = {
  SETUP_STATUS: "/auth/setup-status",
  REGISTER: "/auth/register",
  LOGIN: "/auth/login",
  REFRESH: "/auth/refresh",
  ME: "/auth/me",
  CHANGE_PASSWORD: "/auth/change-password",
  ONBOARDING_COMPLETE: "/auth/onboarding-complete",
} as const;

export const MEMORY_ENDPOINTS = {
  BASE: "/memories",
  BY_ID: (memoryId: string) => `/memories/${memoryId}`,
  HISTORY: (memoryId: string) => `/memories/${memoryId}/history`,
  CONFIGURE: "/configure",
  CONFIGURE_PROVIDERS: "/configure/providers",
  RESET: "/reset",
  GENERATE_INSTRUCTIONS: "/generate-instructions",
} as const;

export const API_KEY_ENDPOINTS = {
  BASE: "/api-keys",
  BY_ID: (keyId: string) => `/api-keys/${keyId}`,
} as const;

export const REQUEST_ENDPOINTS = {
  BASE: "/requests",
} as const;

export const ENTITY_ENDPOINTS = {
  BASE: "/entities",
  BY_ID: (type: string, id: string) =>
    `/entities/${type}/${encodeURIComponent(id)}`,
} as const;

export const CATEGORY_ENDPOINTS = {
  BASE: "/categories",
  BY_ID: (categoryId: string) => `/categories/${categoryId}`,
  ASSIGN: "/categories/assign",
  CLASSIFY: "/categories/classify",
} as const;

export const WEBHOOK_ENDPOINTS = {
  BASE: "/webhooks",
  BY_ID: (webhookId: string) => `/webhooks/${webhookId}`,
  TEST: (webhookId: string) => `/webhooks/${webhookId}/test`,
  ROTATE_SECRET: (webhookId: string) => `/webhooks/${webhookId}/rotate-secret`,
  DELIVERIES: "/webhooks/deliveries/recent",
} as const;

export const ANALYTICS_ENDPOINTS = {
  BASE: "/analytics",
} as const;

export const EXPORT_ENDPOINTS = {
  PREVIEW: "/exports/preview",
  DOWNLOAD: "/exports/download",
} as const;

export const DREAM_ENDPOINTS = {
  CONFIG: "/v1/dream/config",
  STATS: "/v1/dream/stats",
  DECISIONS: "/v1/dream/decisions",
  DECIDE: (decisionId: string, operation: string) =>
    `/v1/dream/decisions/${decisionId}/${operation}`,
  BULK: "/v1/dream/decisions/bulk",
  RUNS: "/v1/dream/runs",
  CANCEL_RUN: (runId: string) => `/v1/dream/runs/${runId}/cancel`,
  PATTERNS: "/v1/dream/patterns",
  LIFECYCLE: (memoryId: string) => `/v1/dream/memories/${memoryId}`,
} as const;
