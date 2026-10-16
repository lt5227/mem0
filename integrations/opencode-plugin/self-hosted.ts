import {existsSync, readFileSync} from "fs";
import {homedir} from "os";
import {join} from "path";

const DEFAULT_SELF_HOSTED_URL = "http://127.0.0.1:8888";
const PROJECT_AGENT_PREFIX = "project:";

export type BackendSettings = {
  mode: "platform" | "self-hosted";
  apiUrl?: string;
  userId?: string;
};

function readSettings(homeDir: string): Record<string, unknown> {
  const path = join(homeDir, ".mem0", "settings.json");
  if (!existsSync(path)) return {};
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return {};
  }
}

function normalizeMode(value: unknown): "platform" | "self-hosted" {
  const normalized = String(value ?? "").trim().toLowerCase().replaceAll("_", "-");
  return ["self-hosted", "selfhosted", "local", "oss"].includes(normalized)
    ? "self-hosted"
    : "platform";
}

export function resolveBackendSettings(
  env: NodeJS.ProcessEnv = process.env,
  homeDir?: string,
): BackendSettings {
  const settings = readSettings(homeDir || env.HOME || env.USERPROFILE || homedir());
  const mode = normalizeMode(env.MEM0_MODE ?? settings.mode);
  const configuredUrl = String(env.MEM0_API_URL ?? settings.api_url ?? "").trim();
  const userId = String(env.MEM0_USER_ID ?? settings.user_id ?? "").trim();
  return {
    mode,
    ...(mode === "self-hosted"
      ? {apiUrl: (configuredUrl || DEFAULT_SELF_HOSTED_URL).replace(/\/+$/, "")}
      : {}),
    ...(userId ? {userId} : {}),
  };
}

function projectAgentId(projectId: string): string {
  if (!projectId || projectId === "*" || projectId.startsWith(PROJECT_AGENT_PREFIX)) return projectId;
  return `${PROJECT_AGENT_PREFIX}${projectId}`;
}

function adaptFilters(value: unknown, defaultUserId: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const filters = value as Record<string, unknown>;

  const orClauses = filters.OR;
  if (Array.isArray(orClauses)) {
    // The Platform plugin uses user_id="*" for its global view. The local
    // server's equivalent is all projects belonging to the configured user.
    if (orClauses.some((item) => (item as Record<string, unknown>)?.user_id === "*")) {
      return {user_id: defaultUserId};
    }
    throw new Error("Self-hosted Mem0 does not support arbitrary OR filters.");
  }

  const flattened: Record<string, unknown> = {};
  const visit = (entry: unknown) => {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) return;
    for (const [rawKey, rawValue] of Object.entries(entry as Record<string, unknown>)) {
      if (rawKey === "AND" && Array.isArray(rawValue)) {
        rawValue.forEach(visit);
        continue;
      }
      if (rawKey === "metadata" && rawValue && typeof rawValue === "object" && !Array.isArray(rawValue)) {
        visit(rawValue);
        continue;
      }
      if (rawKey === "app_id") {
        if (rawValue !== "*") flattened.agent_id = projectAgentId(String(rawValue));
        continue;
      }
      flattened[rawKey] = rawValue;
    }
  };
  visit(filters);
  return flattened;
}

function scopeParams(filters: Record<string, unknown>): Record<string, string> {
  const params: Record<string, string> = {};
  for (const key of ["user_id", "agent_id", "run_id"]) {
    const value = filters[key];
    if (typeof value === "string" && value && value !== "*") params[key] = value;
  }
  return params;
}

export class SelfHostedMemoryClient {
  readonly client: {get: (path: string) => Promise<{data: unknown}>};

  constructor(
    private readonly baseUrl: string,
    private readonly defaultUserId: string,
    private readonly apiKey = "",
  ) {
    this.client = {
      get: async (path: string) => ({data: path.startsWith("/v1/event/")
        ? {event_id: path.split("/").filter(Boolean).at(-1), status: "SUCCEEDED"}
        : await this.request("GET", path)}),
    };
  }

  private async request(
    method: string,
    path: string,
    body?: unknown,
    params?: Record<string, string | number | undefined>,
  ): Promise<any> {
    const url = new URL(`${this.baseUrl}${path}`);
    for (const [key, value] of Object.entries(params ?? {})) {
      if (value !== undefined) url.searchParams.set(key, String(value));
    }
    const headers: Record<string, string> = {"Content-Type": "application/json"};
    if (this.apiKey) headers["X-API-Key"] = this.apiKey;
    const response = await fetch(url, {
      method,
      headers,
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
      signal: AbortSignal.timeout(60_000),
    });
    if (!response.ok) {
      const detail = await response.text().catch(() => response.statusText);
      throw new Error(`Mem0 self-hosted API returned HTTP ${response.status}: ${detail}`);
    }
    if (response.status === 204) return {};
    const text = await response.text();
    return text ? JSON.parse(text) : {};
  }

  async add(messages: Array<Record<string, unknown>>, options: Record<string, unknown>): Promise<any> {
    const payload: Record<string, unknown> = {...options, messages};
    const appId = payload.app_id;
    delete payload.app_id;
    if (typeof appId === "string" && appId && !payload.agent_id) {
      payload.agent_id = projectAgentId(appId);
    }
    return this.request("POST", "/memories", payload);
  }

  async search(query: string, options: Record<string, unknown>): Promise<any> {
    const filters = adaptFilters(options.filters, this.defaultUserId);
    const payload: Record<string, unknown> = {
      query,
      filters,
      top_k: options.topK ?? 10,
    };
    if (options.threshold !== undefined) payload.threshold = options.threshold;
    return this.request("POST", "/search", payload);
  }

  async getAll(options: Record<string, unknown>): Promise<any> {
    const filters = adaptFilters(options.filters, this.defaultUserId);
    return this.request("GET", "/memories", undefined, {
      ...scopeParams(filters),
      top_k: Number(options.pageSize ?? 100),
    });
  }

  async get(id: string): Promise<any> {
    return this.request("GET", `/memories/${encodeURIComponent(id)}`);
  }

  async update(id: string, options: Record<string, unknown>): Promise<any> {
    return this.request("PUT", `/memories/${encodeURIComponent(id)}`, options);
  }

  async delete(id: string): Promise<any> {
    return this.request("DELETE", `/memories/${encodeURIComponent(id)}`);
  }

  async deleteAll(options: Record<string, unknown>): Promise<any> {
    const filters = adaptFilters(options, this.defaultUserId);
    return this.request("DELETE", "/memories", undefined, scopeParams(filters));
  }

  async deleteUsers(options: Record<string, unknown>): Promise<any> {
    const filters = adaptFilters({
      user_id: options.userId,
      agent_id: options.agentId,
      app_id: options.appId,
      run_id: options.runId,
    }, this.defaultUserId);
    return this.request("DELETE", "/memories", undefined, scopeParams(filters));
  }

  async users(): Promise<any> {
    const result = await this.request("GET", "/memories", undefined, {top_k: 1000});
    const rows = Array.isArray(result) ? result : result.results ?? [];
    const entities: Record<string, Set<string>> = {
      user_id: new Set<string>(),
      app_id: new Set<string>(),
      run_id: new Set<string>(),
    };
    for (const row of rows) {
      if (row?.user_id) entities.user_id.add(String(row.user_id));
      if (row?.agent_id) {
        const agentId = String(row.agent_id);
        entities.app_id.add(agentId.startsWith(PROJECT_AGENT_PREFIX)
          ? agentId.slice(PROJECT_AGENT_PREFIX.length)
          : agentId);
      }
      if (row?.run_id) entities.run_id.add(String(row.run_id));
    }
    return Object.fromEntries(Object.entries(entities).map(([key, values]) => [key, [...values].sort()]));
  }
}
