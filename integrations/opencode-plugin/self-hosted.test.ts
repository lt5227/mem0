import {afterEach, beforeEach, describe, expect, test} from "bun:test";
import {mkdtempSync, mkdirSync, writeFileSync} from "fs";
import {tmpdir} from "os";
import {join} from "path";
import {resolveBackendSettings, SelfHostedMemoryClient} from "./self-hosted";

const originalFetch = globalThis.fetch;
const originalPolicy = process.env.MEM0_SCOPE_POLICY;

beforeEach(() => {
  process.env.MEM0_SCOPE_POLICY = "legacy";
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  if (originalPolicy === undefined) delete process.env.MEM0_SCOPE_POLICY;
  else process.env.MEM0_SCOPE_POLICY = originalPolicy;
});

test("resolves the shared self-hosted settings", () => {
  const home = mkdtempSync(join(tmpdir(), "mem0-opencode-settings-"));
  mkdirSync(join(home, ".mem0"));
  writeFileSync(join(home, ".mem0", "settings.json"), JSON.stringify({
    mode: "self-hosted",
    api_url: "http://127.0.0.1:8888/",
    user_id: "alice",
  }));
  expect(resolveBackendSettings({}, home)).toEqual({
    mode: "self-hosted",
    apiUrl: "http://127.0.0.1:8888",
    userId: "alice",
  });
});

describe("SelfHostedMemoryClient", () => {
  test("does not fabricate a successful Platform async event", async () => {
    const client = new SelfHostedMemoryClient("http://127.0.0.1:8888", "alice");
    await expect(client.client.get("/v1/event/unknown/")).rejects.toThrow("synchronous");
  });

  test("paginates local lists without repeating the first page", async () => {
    let url = "";
    globalThis.fetch = (async (input) => {
      url = String(input);
      return new Response(JSON.stringify({results: [1, 2, 3, 4, 5].map(id => ({id: String(id)}))}), {status: 200});
    }) as typeof fetch;
    const client = new SelfHostedMemoryClient("http://127.0.0.1:8888", "alice");
    const result = await client.getAll({filters: {user_id: "alice"}, page: 2, pageSize: 2});
    expect(new URL(url).searchParams.get("top_k")).toBe("5");
    expect(result.results.map((row: any) => row.id)).toEqual(["3", "4"]);
    expect(result.has_more).toBe(true);
  });

  test("rejects pages beyond the local listing window", async () => {
    const client = new SelfHostedMemoryClient("http://127.0.0.1:8888", "alice");
    await expect(client.getAll({page: 101, pageSize: 100})).rejects.toThrow("10000");
  });
  test("maps project scope to the local server agent namespace", async () => {
    let request: {url: string; init?: RequestInit} | undefined;
    globalThis.fetch = (async (input, init) => {
      request = {url: String(input), init};
      return new Response(JSON.stringify({results: []}), {status: 200});
    }) as typeof fetch;

    const client = new SelfHostedMemoryClient("http://127.0.0.1:8888", "alice");
    await client.search("decisions", {
      filters: {AND: [{user_id: "alice"}, {app_id: "mem0ai-mem0"}]},
      topK: 5,
    });

    expect(request?.url).toBe("http://127.0.0.1:8888/search");
    expect(JSON.parse(String(request?.init?.body))).toMatchObject({
      query: "decisions",
      filters: {user_id: "alice", agent_id: "project:mem0ai-mem0"},
      top_k: 5,
    });
  });

  test("maps the platform global filter to all local projects for the user", async () => {
    let body: Record<string, unknown> = {};
    globalThis.fetch = (async (_input, init) => {
      body = JSON.parse(String(init?.body));
      return new Response(JSON.stringify({results: []}), {status: 200});
    }) as typeof fetch;

    const client = new SelfHostedMemoryClient("http://127.0.0.1:8888", "alice");
    await client.search("preferences", {filters: {OR: [{user_id: "*"}]}});
    expect(body.filters).toEqual({user_id: "alice"});
  });
});
