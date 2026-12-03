import {afterEach, describe, expect, it, vi} from "vitest";
import {sharedRequest, withSharedContext} from "../../agent-plugin-core/typescript/src/shared-scope.ts";
import {SelfHostedProvider} from "../providers.ts";

afterEach(() => vi.unstubAllEnvs());

describe("shared-v1 local transport", () => {
  it("keeps long term run identity as provenance for server normalization", () => {
    vi.stubEnv("MEM0_SCOPE_POLICY", "shared-v1");
    const call = sharedRequest("openclaw", "POST", "/memories", {
      messages: [{role: "user", content: "fact"}], user_id: "lilei", project_id: "repo", scope: "project", run_id: "s1",
    });
    expect(call.path).toBe("/v1/shared-memory/memories");
    expect(call.body.session_id).toBe("s1");
    expect(call.body.run_id).toBeUndefined();
    expect(call.body.scope).toBe("project");
  });

  it("removes identity keys from metadata filters before scoped HTTP search", () => {
    vi.stubEnv("MEM0_SCOPE_POLICY", "shared-v1");
    const call = sharedRequest("opencode", "POST", "/search", {query: "x",
      filters: {user_id: "lilei", agent_id: "project:repo", scope: "global", type: "decision"}});
    expect(call.body).toMatchObject({user_id: "lilei", project_id: "repo", source_client: "opencode", scope: "global",
      filters: {type: "decision"}});
  });

  it("uses the ephemeral host conversation ID across new/reset", () => {
    vi.stubEnv("MEM0_SCOPE_POLICY", "shared-v1");
    const result = withSharedContext({sessionKey: "agent:main:main", sessionId: "new-conversation"}, () =>
      sharedRequest("openclaw", "POST", "/memories", {user_id: "lilei", run_id: "agent:main:main"}));
    expect(result.body.session_id).toBe("new-conversation");
  });

  it("binds concurrent host workspaces independently across awaits", async () => {
    vi.stubEnv("MEM0_SCOPE_POLICY", "shared-v1");
    const calls = await Promise.all(["one", "two"].map(project => withSharedContext({project_id: project, agentId: project}, async () => {
      await new Promise(resolve => setTimeout(resolve, 1));
      return sharedRequest("openclaw", "GET", "/memories/id").params;
    })));
    expect(calls.map(call => call.project_id)).toEqual(["one", "two"]);
    expect(calls.map(call => call.owner_agent)).toEqual(["openclaw:one", "openclaw:two"]);
  });

  it("applies context in the actual OpenClaw provider request", async () => {
    vi.stubEnv("MEM0_SCOPE_POLICY", "shared-v1");
    const original = globalThis.fetch;
    let captured: any;
    globalThis.fetch = vi.fn(async (url, options) => {
      captured = {url: String(url), body: JSON.parse(String(options?.body))};
      return new Response(JSON.stringify({results: []}));
    }) as any;
    try {
      await withSharedContext({project_id: "repo", sessionKey: "s1"}, () =>
        new SelfHostedProvider().search("fact", {user_id: "lilei", scope: "private"}));
      expect(captured.url).toContain("/v1/shared-memory/search");
      expect(captured.body).toMatchObject({project_id: "repo", source_client: "openclaw", scope: "private", session_id: "s1"});
    } finally { globalThis.fetch = original; }
  });
});
