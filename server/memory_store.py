"""Shared read/filter/update helpers for memories stored outside the app database."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from memory_lifecycle import (
    INACTIVE_STATES,
    Resolver,
    apply_read_rules,
    is_expired,
    reader_notes,
)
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


LINK_KEYS = ("lifecycle_state", "replaced_by", "lifecycle_at")

_payload_lock = threading.Lock()


def _unwrap(results: Any) -> list[Any]:
    return results[0] if results and isinstance(results, list) and isinstance(results[0], list) else results or []


def list_memory_rows(limit: int | None = SCAN_LIMIT, filters: dict[str, Any] | None = None) -> list[Any]:
    params = {"filters": filters} if filters else {}
    return _unwrap(get_memory_instance().vector_store.list(top_k=limit, **params))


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


def parse_timestamp(value: Any) -> datetime | None:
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
        created_at = parse_timestamp(memory.get("created_at"))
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


def patch_memory_payload(memory_id: str, changes: dict[str, Any]) -> bool:
    """Set payload keys without touching the others; a value of None removes the key.

    ``vector_store.update`` replaces the whole payload, so two background jobs that
    each read, change and write a row would undo one another. PostgreSQL merges in
    one statement. Other stores fall back to a write that is serialized per process.
    """
    store = get_memory_instance().vector_store
    values = {key: value for key, value in changes.items() if value is not None}
    removed = [key for key, value in changes.items() if value is None]
    if type(store).__name__ == "PGVector":
        from mem0.vector_stores.pgvector import Json, sql

        store._ensure_collection()
        with store._get_cursor(commit=True) as cur:
            cur.execute(
                sql.SQL("UPDATE {} SET payload = (payload - %s::text[]) || %s::jsonb WHERE id = %s").format(
                    store._col()
                ),
                (removed, Json(values), memory_id),
            )
            return cur.rowcount > 0
    with _payload_lock:
        row = store.get(vector_id=memory_id)
        if row is None:
            return False
        payload = {key: value for key, value in (row.payload or {}).items() if key not in removed}
        store.update(vector_id=memory_id, payload={**payload, **values})
        return True


def set_memory_categories(memory_id: str, categories: list[str]) -> bool:
    return patch_memory_payload(
        memory_id,
        {"categories": sorted(set(categories)), "categorized_at": datetime.now(timezone.utc).isoformat()},
    )


def get_memory_row(memory_id: str) -> dict[str, Any] | None:
    row = get_memory_instance().vector_store.get(vector_id=memory_id)
    return serialize_memory(row) if row is not None else None


def search_current(
    query: str, filters: dict[str, Any], *, latest_only: bool = True, include_merged: bool = False, **params: Any
) -> dict[str, Any]:
    """Search one plain filter and return current versions, like the hosted ``search`` does."""
    memory = get_memory_instance()
    limit = params.get("top_k")
    response = memory.search(query=query, filters=filters, **params)
    rows = response.get("results") if isinstance(response, dict) else response
    if not rows or not isinstance(rows, list):
        return response

    def may_return(row: dict[str, Any]) -> bool:
        same_entity = all(row.get(key) == filters[key] for key in ("user_id", "agent_id", "run_id") if key in filters)
        only_entity = set(filters) <= {"user_id", "agent_id", "run_id"}
        return only_entity and same_entity and (params.get("show_expired") or not is_expired(row))

    def current(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return apply_read_rules(
            found,
            Resolver(get_memory_row),
            latest_only=latest_only,
            include_merged=include_merged,
            may_return=may_return,
        )

    result = current(rows)
    if limit and len(result) < limit <= len(rows):
        # Hidden memories used up result slots; look further down once.
        result = current(memory.search(query=query, filters=filters, **{**params, "top_k": limit * 4})["results"])
    for row in result:
        if notes := reader_notes(row):
            row["memory"] = notes + str(row.get("memory") or "")
    result = result[:limit] if limit else result
    return {**response, "results": result} if isinstance(response, dict) else result


def older_versions(memory_id: str) -> list[dict[str, Any]]:
    """Return every memory that this one replaced, directly or through another one."""
    found: dict[str, dict[str, Any]] = {}
    queue = [memory_id]
    while queue:
        for row in list_memory_rows(None, {"replaced_by": queue.pop()}):
            if str(row.id) not in found and str(row.id) != memory_id:
                found[str(row.id)] = serialize_memory(row)
                queue.append(str(row.id))
    return list(found.values())


def delete_memory_and_links(
    memory_id: str,
    *,
    delete_linked: bool = False,
    may_delete: Callable[[dict[str, Any]], bool] = lambda row: True,
) -> dict[str, list[str]]:
    """Delete a memory and keep the memories it replaced consistent.

    With ``delete_linked`` the replaced versions are deleted too. Without it they
    move on to the deleted memory's own replacement, or become active again when it
    was the current version.
    """
    memory = get_memory_instance()
    row = get_memory_row(memory_id)
    linked = older_versions(memory_id) if row else []
    memory.delete(memory_id=memory_id)
    result: dict[str, list[str]] = {"deleted": [memory_id], "restored": []}
    if delete_linked:
        removable = [item for item in linked if may_delete(item)]
        for item in removable:
            memory.delete(memory_id=item["id"])
            result["deleted"].append(item["id"])
        linked = [item for item in linked if item not in removable]
    if not linked:
        return result
    state, current = Resolver(get_memory_row).resolve(row)
    successor = row["metadata"].get("replaced_by") if state in INACTIVE_STATES and current is not row else None
    for item in linked:
        if item["metadata"].get("replaced_by") not in result["deleted"]:
            continue
        if successor:
            patch_memory_payload(item["id"], {"replaced_by": successor})
        else:
            patch_memory_payload(item["id"], dict.fromkeys(LINK_KEYS))
            result["restored"].append(item["id"])
    return result
