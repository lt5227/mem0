# Local Data Tools

The self-hosted dashboard includes four administrative data tools. They are local-first features: their state is stored in the application's PostgreSQL database or in existing memory payloads, and no Mem0 Cloud account is required.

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

## Architecture

```text
Dashboard pages
  -> typed REST client
    -> FastAPI routers
      -> app PostgreSQL: categories, webhook config/deliveries, request logs
      -> Mem0 vector store: memories and category payload metadata
      -> configured Mem0 LLM: optional category classification
      -> outbound HTTPS: signed webhook deliveries
```

Categories are stored as a taxonomy in the app database while assignments live in each vector-store payload under `categories`. This keeps the vector store as the source of truth for memory content and prevents a second memory table from drifting out of sync.

Webhook execution is isolated in `webhook_dispatch.py`; memory routes only enqueue event payloads after a successful operation. Export and category code share `memory_store.py` for bounded scans, serialization, filtering, and payload updates. Analytics reads the existing `request_logs` table and does not introduce a second telemetry pipeline.

## Persistence

Alembic migration `007_local_data_tools` creates:

- `categories`
- `webhook_subscriptions`
- `webhook_deliveries`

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

All endpoints require dashboard administrator authentication. The generated OpenAPI page at `/docs` is the canonical request/response reference.

## Operational limits

- Category counts and exports scan at most 10,000 memories per request.
- Analytics examines at most 100,000 recent audit rows in the selected range.
- Automatic classification batches at most 200 memories per request.
- Webhook delivery is best-effort background work. The history table is the audit record; it is not a durable distributed queue.
