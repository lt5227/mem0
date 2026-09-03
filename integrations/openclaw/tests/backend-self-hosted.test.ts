import {afterEach, describe, expect, it} from "vitest";
import {SelfHostedProvider} from "../providers.ts";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

describe("SelfHostedProvider", () => {
  it("uses the existing REST search endpoint and X-API-Key", async () => {
    let request: {url: string; init?: RequestInit} | undefined;
    globalThis.fetch = (async (input, init) => {
      request = {url: String(input), init};
      return new Response(JSON.stringify({results: [{id: "m1", memory: "Use pnpm"}]}), {status: 200});
    }) as typeof fetch;

    const provider = new SelfHostedProvider("http://127.0.0.1:8888/", "local-key");
    const results = await provider.search("package manager", {
      user_id: "alice",
      top_k: 3,
      filters: {metadata: {type: "decision"}},
    });

    expect(request?.url).toBe("http://127.0.0.1:8888/search");
    expect(new Headers(request?.init?.headers).get("X-API-Key")).toBe("local-key");
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      query: "package manager",
      filters: {user_id: "alice", type: "decision"},
      top_k: 3,
    });
    expect(results[0]).toMatchObject({id: "m1", memory: "Use pnpm"});
  });

  it("lists memories without requiring an API key", async () => {
    let request: {url: string; init?: RequestInit} | undefined;
    globalThis.fetch = (async (input, init) => {
      request = {url: String(input), init};
      return new Response(JSON.stringify({results: []}), {status: 200});
    }) as typeof fetch;

    const provider = new SelfHostedProvider();
    await provider.getAll({user_id: "alice", page_size: 1});

    expect(request?.url).toBe("http://127.0.0.1:8888/memories?user_id=alice&top_k=1");
    expect(new Headers(request?.init?.headers).has("X-API-Key")).toBe(false);
  });
});
