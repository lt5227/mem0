/**
 * An extraction reply that cannot be parsed must never look like "nothing to
 * remember". add() used to resolve with an empty result, so callers saw a
 * successful write that had stored nothing. A bad reply is now requested once
 * more, and a second bad reply rejects with the same `LLMError` as a failed
 * model call. Mirrors tests/memory/test_unparseable_extraction_is_not_lost.py.
 */
/// <reference types="jest" />
import { Memory, LLMError } from "../src/memory";

jest.setTimeout(15000);

// Mock Google modules to prevent @google/genai crash in CI
jest.mock("../src/embeddings/google", () => ({
  GoogleEmbedder: jest.fn(),
}));
jest.mock("../src/llms/google", () => ({
  GoogleLLM: jest.fn(),
}));

const mockGenerateResponse = jest.fn();
jest.mock("../src/llms/openai", () => ({
  OpenAILLM: jest.fn().mockImplementation(() => ({
    generateResponse: mockGenerateResponse,
  })),
}));

const mockEmbedding = new Array(1536).fill(0.1);
jest.mock("../src/embeddings/openai", () => ({
  OpenAIEmbedder: jest.fn().mockImplementation(() => ({
    embed: jest.fn().mockResolvedValue(mockEmbedding),
    embedBatch: jest
      .fn()
      .mockImplementation((texts: string[]) =>
        Promise.resolve(texts.map(() => mockEmbedding)),
      ),
    embeddingDims: 1536,
  })),
}));

const FACT = "The API listens on port 8000";
const GOOD = JSON.stringify({
  memory: [{ id: "0", text: FACT, attributed_to: "user" }],
});

const UNUSABLE: Array<[string, unknown]> = [
  [
    "an unescaped quote",
    '{"memory": [{"id": "0", "text": "The "main" API listens on port 8000"}]}',
  ],
  // extractJson() finds a nested fragment that parses in the next three replies:
  // the empty list, or the first memory without its siblings.
  [
    "an unescaped quote beside an empty list",
    '{"memory": [{"id": "0", "text": "The "main" API", "linked_memory_ids": []}]}',
  ],
  [
    "an unescaped quote in the second memory",
    '{"memory": [{"id": "0", "text": "Uses Redis"}, {"id": "1", "text": "The "main" API"}]}',
  ],
  [
    "a reply truncated in the second memory",
    '{"memory": [{"id": "0", "text": "Uses Redis"}, {"id": "1", "text": "The',
  ],
  [
    "a reply truncated in the first memory",
    '{"memory": [{"id": "0", "text": "The',
  ],
  ["prose", "I could not find a tool for that."],
  ["a list instead of an object", "[]"],
  ["a JSON null", "null"],
  ["a memory field that is not a list", '{"memory": "none"}'],
  // The prompt asks for {"memory": []} when nothing is worth storing. Providers
  // return "" when the model gave no answer: blocked, truncated or reasoning only.
  ["an empty reply", ""],
  ["a blank reply", " \n"],
  ["no reply", undefined],
  ["only thinking", "<think>Two facts here.</think>"],
];

describe("Memory - unusable extraction replies", () => {
  let memory: Memory;
  let userId: string; // new for each test, so stored facts never deduplicate
  let testNumber = 0;
  let saveMessages: jest.SpyInstance;
  let insert: jest.SpyInstance;

  const replyWith = (...replies: unknown[]) => {
    for (const reply of replies) {
      mockGenerateResponse.mockResolvedValueOnce(reply);
    }
  };
  const add = () => memory.add(FACT, { userId });

  beforeAll(async () => {
    memory = new Memory({
      version: "v1.1",
      embedder: {
        provider: "openai",
        config: { apiKey: "test-key", model: "text-embedding-3-small" },
      },
      vectorStore: {
        provider: "memory",
        config: {
          collectionName: "test-extraction-parse",
          dimension: 1536,
          dbPath: ":memory:",
        },
      },
      llm: { provider: "openai", config: { apiKey: "test-key" } },
      historyDbPath: ":memory:",
    });
    await memory.getAll({ filters: { user_id: "init" } }); // wait for init
  });

  beforeEach(() => {
    userId = `extraction_parse_${testNumber++}`;
    mockGenerateResponse.mockReset();
    jest.spyOn(console, "error").mockImplementation(() => {});
    saveMessages = jest.spyOn((memory as any).db, "saveMessages");
    insert = jest.spyOn((memory as any).vectorStore, "insert");
  });

  afterEach(() => {
    // Not restoreAllMocks(): it would also reset the mocked embedder.
    saveMessages.mockRestore();
    insert.mockRestore();
    (console.error as jest.Mock).mockRestore();
  });

  afterAll(async () => {
    await memory.reset();
  });

  test.each(UNUSABLE)("%s is requested again", async (_name, bad) => {
    replyWith(bad, GOOD);

    const { results } = await add();

    expect(results.map((r) => r.memory)).toEqual([FACT]);
    const [first, second, ...rest] = mockGenerateResponse.mock.calls;
    expect(second).toEqual(first);
    expect(rest).toHaveLength(0);
    expect(insert).toHaveBeenCalledTimes(1);
    expect(saveMessages).toHaveBeenCalledTimes(1);
  });

  test.each(UNUSABLE)(
    "%s twice rejects with LLMError and leaves nothing behind",
    async (_name, bad) => {
      // A third reply is available, so this also proves the retry is bounded.
      replyWith(bad, bad, GOOD);

      const error = await add().catch((e) => e);

      expect(error).toBeInstanceOf(LLMError);
      expect(error.message).toContain("LLM extraction failed");
      expect(error.cause).toBeInstanceOf(Error);
      expect(mockGenerateResponse).toHaveBeenCalledTimes(2);
      expect(insert).not.toHaveBeenCalled();
      // A caller that retries must not find this turn already in the history.
      expect(saveMessages).not.toHaveBeenCalled();
    },
  );

  test("a failed call during the second request rejects with its cause", async () => {
    const outage = new Error("503 from the provider");
    replyWith(UNUSABLE[0][1]);
    mockGenerateResponse.mockRejectedValueOnce(outage);

    const error = await add().catch((e) => e);

    expect(error).toBeInstanceOf(LLMError);
    expect(error.cause).toBe(outage);
  });

  test.each([
    ["plain", '{"memory": []}'],
    ["fenced", '```json\n{"memory": []}\n```'],
    ["wrapped in prose", 'Nothing to store: {"memory": []}'],
  ])(
    "a valid empty result (%s) is neither retried nor an error",
    async (_name, reply) => {
      replyWith(reply, GOOD);

      await expect(add()).resolves.toEqual({ results: [] });

      expect(mockGenerateResponse).toHaveBeenCalledTimes(1);
      expect(insert).not.toHaveBeenCalled();
      expect(saveMessages).toHaveBeenCalledTimes(1);
    },
  );

  test.each([
    // LangchainLLM always answers with an object, because AIMessage.tool_calls
    // defaults to []. Some OpenAI-compatible servers send tool_calls: [] too.
    [
      "an LLMResponse object",
      { content: GOOD, role: "assistant", toolCalls: [] },
    ],
    ["a result wrapped in a list", `[${GOOD}]`],
    [
      "memories without the optional fields",
      `{"memory": [{"text": "${FACT}"}]}`,
    ],
  ])("%s is stored without a second request", async (_name, reply) => {
    replyWith(reply);

    const { results } = await add();

    expect(results.map((r) => r.memory)).toEqual([FACT]);
    expect(mockGenerateResponse).toHaveBeenCalledTimes(1);
  });
});
