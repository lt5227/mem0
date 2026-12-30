export interface Memory {
  id: string;
  memory: string;
  user_id?: string;
  agent_id?: string;
  run_id?: string;
  categories?: string[];
  metadata?: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  description: string;
  color: string;
  auto_assign: boolean;
  memory_count: number;
  created_at: string;
  updated_at: string;
}

export interface CategoryListResponse {
  items: Category[];
  total: number;
  assigned_memories: number;
  uncategorized_memories: number;
  scanned_memories: number;
}

export interface WebhookSubscription {
  id: string;
  name: string;
  url: string;
  events: string[];
  active: boolean;
  secret_hint: string;
  created_at: string;
  updated_at: string;
}

export interface WebhookListResponse {
  items: WebhookSubscription[];
  supported_events: string[];
}

export interface WebhookCreated extends WebhookSubscription {
  signing_secret: string;
}

export interface WebhookDelivery {
  id: string;
  webhook_id: string;
  webhook_name: string;
  event_id: string;
  event_type: string;
  status: "pending" | "delivered" | "failed";
  attempts: number;
  response_status: number | null;
  last_error: string | null;
  created_at: string;
  delivered_at: string | null;
}

export interface AnalyticsTrendPoint {
  timestamp: string;
  requests: number;
  errors: number;
  avg_latency_ms: number;
}

export interface AnalyticsOperation {
  method: string;
  path: string;
  count: number;
  avg_latency_ms: number;
  error_rate: number;
}

export interface AnalyticsResponse {
  range: "24h" | "7d" | "30d";
  from: string;
  to: string;
  total_requests: number;
  success_rate: number;
  error_count: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  truncated: boolean;
  trend: AnalyticsTrendPoint[];
  operations: AnalyticsOperation[];
  status_codes: Array<{ name: string; value: number }>;
}

export interface ExportPreview {
  total: number;
  sample: Memory[];
  limit: number;
  truncated: boolean;
}

export interface ApiKey {
  id: string;
  label: string;
  key_prefix: string;
  created_at: string;
  last_used_at: string | null;
}

export interface ApiKeyCreateResponse {
  id: string;
  label: string;
  key: string;
  key_prefix: string;
  created_at: string;
}

export interface ApiRequestLog {
  id: string;
  created_at: string;
  method: string;
  path: string;
  status_code: number;
  latency_ms: number;
  auth_type: string;
}

export type EntityType = "user" | "agent" | "run";

export interface Entity {
  id: string;
  type: EntityType;
  total_memories: number;
  created_at: string | null;
  updated_at: string | null;
}

export type DreamMode = "off" | "review" | "auto";
export type DreamAction =
  | "supersede"
  | "merge"
  | "correct"
  | "expire"
  | "synthesize";
export type DreamStatus =
  | "pending"
  | "applied"
  | "rejected"
  | "undone"
  | "stale";

export interface DreamConfig {
  mode: DreamMode;
  supersede: boolean;
  merge: boolean;
  correct: boolean;
  expire: boolean;
  second_look: boolean;
  min_confidence: number;
  volatile_days: number;
  sweep_minutes: number;
  synthesis: {
    enabled: boolean;
    interval_days: number;
    min_memories: number;
    since: string | null;
  };
}

export interface DreamMemory {
  id: string;
  memory: string | null;
  type?: string;
  created_at?: string;
}

export interface DreamDecision {
  id: string;
  user_id: string;
  bucket: string;
  action: DreamAction;
  status: DreamStatus;
  reason: string;
  confidence: number;
  details: { expiration_date?: string; conflict?: string };
  created_at: string;
  decided_at: string | null;
  decided_by: string;
  memory_id: string;
  target_id: string | null;
  memory?: DreamMemory | null;
  target?: DreamMemory | null;
}

export interface DreamRun {
  id: string;
  kind: "sweep" | "backfill" | "synthesis";
  status: string;
  stats: { total?: number; done?: number; applied?: number; review?: number };
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface DreamStats {
  total: number;
  active: number;
  superseded: number;
  merged: number;
  expired: number;
  corrected: number;
  synthesized: number;
  unchecked: number;
  pending: number;
  failed_checks: number;
  running: DreamRun | null;
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface DreamPattern extends DreamMemory {
  bucket: string;
  sources: DreamMemory[];
}

export interface MemoryLifecycle {
  memory: {
    lifecycle_state: "active" | "superseded" | "merged";
    corrections?: Array<{ id: string; note: string; date: string }>;
  };
  current_version: DreamMemory | null;
  older_versions: Array<DreamMemory & { lifecycle_state: string }>;
  sources: DreamMemory[];
}
