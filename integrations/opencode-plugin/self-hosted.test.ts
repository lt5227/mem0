import {afterEach, describe, expect, test} from "bun:test";
import {mkdtempSync, mkdirSync, writeFileSync} from "fs";
import {tmpdir} from "os";
import {join} from "path";
import {resolveBackendSettings, SelfHostedMemoryClient} from "./self-hosted";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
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
