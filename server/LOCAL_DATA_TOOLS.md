# Local Data Tools

The self-hosted dashboard includes five administrative data tools. They are local-first features: their state is stored in the application's PostgreSQL database or in existing memory payloads, and no Mem0 Cloud account is required.

## Product requirements

### Categories

- Create, edit, color-code, enable, and delete a reusable category taxonomy.
- Show category and assignment counts without duplicating memory records.
- Assign one or more categories to selected memory IDs.
- Classify uncategorized or all memories with the configured Mem0 LLM.
- Optionally classify newly created memories in a background task.
- Keep assignments valid when a category is renamed, and remove assignments when it is deleted.

### Webhooks

- Create endpoints with a name, URL, event subscriptions, and active state.
- Support `memory.created`, `memory.updated`, `memory.deleted`, and `memory.searched`.
- Sign each request using `HMAC-SHA256(secret, raw_body)` in `X-Mem0-Signature`.
- Retry transient failures up to three times, recording status, latency, attempt count, and response detail.
- Allow a manual test, active-state toggle, secret rotation, editing, deletion, and recent-delivery inspection.
- Return the secret only at creation or rotation time.

### Analytics

- Aggregate the existing request audit log for 24-hour, 7-day, and 30-day ranges.
- Show total requests, success rate, average latency, p95 latency, request trend, status distribution, and top operations.
- Avoid recursively logging analytics requests into their own metrics.

### Export

- Filter by user, agent, run, category, and creation time.
- Preview the result count and a small sample before downloading.
- Download JSON, flattened CSV, or a JSON Schema describing the portable export format.
- Keep a bounded scan limit and expose truncation in the preview response.

### Dream

- Judge each new memory against similar, older ones of the same user and bucket, after the request that stored it was answered.
- Replace outdated memories, merge duplicates, correct partly outdated ones, and expire passing states.
- Propose only (`review`), or apply confident proposals at once (`auto`).
- Record the reason, confidence and origin of every change, and undo each one.
- Judge memories stored earlier only when asked, in order, with progress and cancel.
- Optionally write pattern memories that link to their evidence.

User documentation: `docs/open-source/features/dream.mdx`.

## Architecture

```text
Dashboard pages
  -> typed REST client
    -> FastAPI routers
      -> app PostgreSQL: categories, webhook config/deliveries, request logs
      -> Mem0 vector store: memories and category payload metadata
      -> configured Mem0 LLM: optional category classification, Dream decisions
      -> outbound HTTPS: signed webhook deliveries
```

Categories are stored as a taxonomy in the app database while assignments live in each vector-store payload under `categories`. This keeps the vector store as the source of truth for memory content and prevents a second memory table from drifting out of sync.

Webhook execution is isolated in `webhook_dispatch.py`; memory routes only enqueue event payloads after a successful operation. Export and category code share `memory_store.py` for bounded scans, serialization, filtering, and payload updates. Analytics reads the existing `request_logs` table and does not introduce a second telemetry pipeline.

### How Dream is built

| Module | Responsibility |
|---|---|
| `memory_lifecycle.py` | Read rules, without I/O: which memory is current, what a search returns |
| `dream/judge.py` | Prompts, and strict parsing of the answers |
| `dream/decisions.py` | Record, apply, reject and undo one change |
| `dream/runner.py` | New memories, sweep, backfill, repair of marks |
| `dream/synthesis.py` | Pattern memories |
| `routers/dream.py` | Endpoints |

The reasons behind the design:

- **Marks live in the payload, decisions in the app database.** Reads need the marks for every row, so they sit next to the text and use the field names of the hosted platform. The history of decisions is only needed for review and undo.
- **A mark counts only while the replacing memory stands.** Reads check this every time. A memory therefore comes back when its replacement is deleted, even by a path that knows nothing about Dream, such as `delete_all`.
- **Similarity selects candidates and never decides.** Two memories that differ only in a number are very similar and may both be true. The model decides, and a second call that sees only the one pair has to confirm it. That call must quote both statements and say whether both can hold at the same time.
- **Code checks what the model says.** User, bucket, dates, text hashes, pins and loops are checked again when a change is applied. An answer that cannot be parsed changes nothing.
- **Partly outdated memories are corrected, not hidden.** In a real store they were more common than memories that were outdated as a whole.
- **A decision that a person turned down stays turned down** until the text of the memory changes.
- **Age alone changes nothing.** A root cause or a preference can be a year old and still hold.
- **`GET` lists everything by default.** Clients synchronize and delete from the listing, so a hidden row would turn into an orphan.

## Persistence

Alembic migration `007_local_data_tools` creates:

- `categories`
- `webhook_subscriptions`
- `webhook_deliveries`

Alembic migration `008_dream` creates `dream_decisions`, `dream_checks` and `dream_runs`. The settings of Dream are one row in the existing `settings` table.

Category assignments remain in vector-store payloads. The migration is applied automatically by the Docker startup flow, or manually with:

```bash
cd server
hatch run server:alembic upgrade head
```

## API surface

| Area | Endpoints |
|---|---|
| Categories | `GET/POST /categories`, `PUT/DELETE /categories/{id}`, `POST /categories/assign`, `POST /categories/classify` |
| Webhooks | `GET/POST /webhooks`, `PUT/DELETE /webhooks/{id}`, `POST /webhooks/{id}/test`, `POST /webhooks/{id}/rotate-secret`, `GET /webhooks/deliveries/recent` |
| Analytics | `GET /analytics/summary?range=24h|7d|30d` |
| Export | `GET /exports/preview`, `GET /exports/download?format=json|csv|schema` |
| Dream | `/v1/dream/config`, `/stats`, `/decisions`, `/runs`, `/patterns`, `/memories/{id}` |

All endpoints require dashboard administrator authentication, except `GET /v1/dream/config` and `GET /v1/dream/memories/{id}`, which need a valid key. The generated OpenAPI page at `/docs` is the canonical request/response reference.

## Operational limits

- Category counts and exports scan at most 10,000 memories per request.
- Analytics examines at most 100,000 recent audit rows in the selected range.
- Automatic classification batches at most 200 memories per request.
- Dream runs one sweep, backfill or synthesis at a time. PostgreSQL holds that lock, so it also covers several server processes.
- A memory whose judgment failed is tried again by later sweeps, up to four times in total.
- Webhook delivery is best-effort background work. The history table is the audit record; it is not a durable distributed queue.
