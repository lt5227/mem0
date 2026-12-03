/** Local shared-v1 transport context, separate from Platform scoping. */
import {AsyncLocalStorage} from "node:async_hooks";
import {execFileSync} from "node:child_process";
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {homedir} from "node:os";
import {join, resolve} from "node:path";
import {parseProjectFromRemote} from "./identity.ts";

type Values = Record<string, any>;
const requestContext = new AsyncLocalStorage<Values>();

export function sharedSettings(): Values {
  try { return JSON.parse(readFileSync(join(homedir(), ".mem0/settings.json"), "utf8")); }
  catch { return {}; }
}

export function sharedScopeEnabled(): boolean {
  return ["shared-v1", "shared-v2"].includes(process.env.MEM0_SCOPE_POLICY ?? sharedSettings().scope_policy);
}

export function sharedProject(workspace?: string): string | undefined {
  if (process.env.MEM0_PROJECT_ID?.trim()) return process.env.MEM0_PROJECT_ID.trim();
  const cwd = resolve(workspace || process.env.MEM0_WORKSPACE || process.cwd());
  let mapping: Values = {};
  try { mapping = JSON.parse(readFileSync(join(homedir(), ".mem0/project_map.json"), "utf8")); } catch {}
  const paths = Object.keys(mapping).filter(key => key.startsWith("/") && (cwd === key || cwd.startsWith(key + "/")));
  if (paths.length) return mapping[paths.sort((a, b) => b.length - a.length)[0]] || undefined;
  try {
    const remote = execFileSync("git", ["remote", "get-url", "origin"], {cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"]}).trim();
    const key = "remote:" + createHash("sha256").update(remote).digest("hex").slice(0, 16);
    return mapping[key] || parseProjectFromRemote(remote) || undefined;
  } catch { return undefined; }
}

export function withSharedContext<T>(context: Values, action: () => T): T {
  return requestContext.run(context, action);
}

export function sharedContext(client: string, values: Values = {}): Values {
  const current = requestContext.getStore() || {};
  const metadata = values.metadata || {};
  const user = values.user_id || current.user_id || sharedSettings().user_id;
  const project = values.project_id || values.app_id || current.project_id || sharedProject(current.workspaceDir);
  const owner = values.owner_agent || current.owner_agent || (current.agentId ? `${client}:${current.agentId}` : undefined);
  const session = values.session_id || (client === "openclaw" ? current.sessionId : undefined) || values.run_id || metadata.session_id || current.sessionKey || process.env.MEM0_SESSION_ID;
  const rawScope = values.scope || current.scope || (values.run_id ? "session" : "auto");
  const scope = rawScope === "all" || rawScope === "long-term" ? "auto" : rawScope;
  return {user_id: user, source_client: client, scope,
    ...(project ? {project_id: project} : {}), ...(owner ? {owner_agent: owner} : {}),
    ...(session ? {session_id: session} : {})};
}

export function sharedRequest(client: string, method: string, path: string, body?: any, params: Values = {}): {path: string; body: any; params: Values} {
  if (!sharedScopeEnabled() || !/^\/(memories|search)(\/|$)/.test(path)) return {path, body, params};
  const values = {...params, ...(body || {})};
  const filters = {...(values.filters || {})};
  const agent = filters.agent_id;
  if (filters.scope && !values.scope) values.scope = filters.scope;
  if (path === "/search" && requestContext.getStore()?.automatic && !values.scope) values.scope = "auto";
  const context = sharedContext(client, {...values, user_id: values.user_id || filters.user_id,
    project_id: values.project_id || (typeof agent === "string" && agent.startsWith("project:") ? agent.slice(8) : undefined),
    run_id: values.run_id || filters.run_id});
  for (const key of ["user_id", "agent_id", "run_id", "app_id", "scope"]) delete filters[key];
  if (method === "POST") {
    const payload = {...body, ...context};
    delete payload.agent_id; delete payload.app_id; delete payload.run_id;
    if (path === "/search") {
      payload.filters = filters;
      payload.automatic = values.automatic ?? requestContext.getStore()?.automatic ?? false;
    }
    return {path: "/v1/shared-memory" + path, body: payload, params: {}};
  }
  const query = {...params, ...context};
  delete query.agent_id; delete query.run_id; delete query.app_id;
  if (method === "DELETE" && path === "/memories" && requestContext.getStore()?.confirm === true) query.confirm = true;
  return {path: "/v1/shared-memory" + path, body, params: query};
}
