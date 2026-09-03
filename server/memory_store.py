"""Shared read/filter/update helpers for memories stored outside the app database."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from server_state import get_memory_instance

SCAN_LIMIT = 10_000
RESERVED_PAYLOAD_KEYS = {
    "data",
    "user_id",
    "agent_id",
    "run_id",
    "hash",
    "created_at",
    "updated_at",
    "expiration_date",
    "text_lemmatized",
    "categories",
    "categorized_at",
}


def list_memory_rows(limit: int = SCAN_LIMIT) -> list[Any]:
    results = get_memory_instance().vector_store.list(top_k=limit)
    return results[0] if results and isinstance(results, list) and isinstance(results[0], list) else results or []


def serialize_memory(row: Any) -> dict[str, Any]:
    payload = getattr(row, "payload", None) or {}
    return {
        "id": str(getattr(row, "id", "")),
        "memory": payload.get("data", ""),
        "user_id": payload.get("user_id"),
        "agent_id": payload.get("agent_id"),
        "run_id": payload.get("run_id"),
        "hash": payload.get("hash"),
        "categories": list(payload.get("categories") or []),
        "expiration_date": payload.get("expiration_date"),
        "metadata": {key: value for key, value in payload.items() if key not in RESERVED_PAYLOAD_KEYS},
        "created_at": payload.get("created_at"),
        "updated_at": payload.get("updated_at"),
    }


def _parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def filter_memories(
    rows: list[Any],
    *,
    user_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    category: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for row in rows:
        memory = serialize_memory(row)
        if user_id and memory.get("user_id") != user_id:
            continue
        if agent_id and memory.get("agent_id") != agent_id:
            continue
        if run_id and memory.get("run_id") != run_id:
            continue
        if category and category not in memory.get("categories", []):
            continue
        created_at = _parse_timestamp(memory.get("created_at"))
        if created_after and (created_at is None or created_at < created_after):
            continue
        if created_before and (created_at is None or created_at > created_before):
            continue
        filtered.append(memory)
    return filtered


def memory_ids_from_add_response(response: Any) -> list[str]:
    if not isinstance(response, dict):
        return []
    results = response.get("results") or []
    return [str(item["id"]) for item in results if isinstance(item, dict) and item.get("id")]


def set_memory_categories(memory_id: str, categories: list[str]) -> bool:
    memory = get_memory_instance()
    row = memory.vector_store.get(vector_id=memory_id)
    if row is None:
        return False
    payload = dict(getattr(row, "payload", None) or {})
    payload["categories"] = sorted(set(categories))
    payload["categorized_at"] = datetime.now(timezone.utc).isoformat()
    memory.vector_store.update(vector_id=memory_id, payload=payload)
    return True
