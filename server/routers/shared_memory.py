"""Versioned local sharing contract. Existing REST routes remain compatible."""

from contextlib import contextmanager
from typing import Any, Literal

from auth import require_admin, verify_auth
from dream.decisions import forget
from dream.runner import after_update, judge_later
from errors import upstream_error
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from memory_lifecycle import (
    INACTIVE_STATES,
    Resolver,
    apply_read_rules,
    field_of,
    is_expired,
    label,
    reader_notes,
)
from memory_store import (
    delete_memory_and_links,
    get_memory_row,
    memory_ids_from_add_response,
    serialize_memory,
)
from pydantic import BaseModel, Field
from routers.categories import classify_new_memories
from scope_policy import (
    POLICY_VERSION,
    SCOPES,
    SYSTEM_METADATA,
    ScopeContext,
    annotate,
    check_memory_scope,
    explicit_supersessions,
    memory_scope,
    merge_results,
    read_plans,
    select_automatic,
    validate_metadata_filters,
    write_parameters,
)
from server_state import get_memory_instance
from webhook_dispatch import dispatch_webhook_event

Scope = Literal["auto", "personal", "project", "private", "session", "global", "legacy"]
router = APIRouter(prefix="/v1/shared-memory", tags=["shared-memory"], dependencies=[Depends(verify_auth)])


class ScopeFields(BaseModel):
    user_id: str
    source_client: str
    project_id: str | None = None
    owner_agent: str | None = None
    session_id: str | None = None
    scope: Scope = "auto"

    def context(self):
        return ScopeContext(**self.model_dump(include={"user_id", "source_client", "project_id", "owner_agent", "session_id"}))


class Create(ScopeFields):
    messages: list[dict[str, Any]]
    metadata: dict[str, Any] = Field(default_factory=dict)
    infer: bool = True
    expiration_date: str | None = None
    prompt: str | None = Field(None, max_length=30000)


class Search(ScopeFields):
    query: str
    filters: dict[str, Any] = Field(default_factory=dict)
    top_k: int = Field(10, ge=1, le=1000)
    threshold: float = Field(0.1, ge=0, le=1)
    show_expired: bool = False
    automatic: bool = False
    latest_only: bool = True
    include_merged: bool = False
    origin_session_id: str | None = Field(None, min_length=1, max_length=512, pattern=r"^[^\x00-\x1f*]+$")


class Update(BaseModel):
    text: str | None = None
    metadata: dict[str, Any] | None = None
    expiration_date: str | None = None


@contextmanager
def _errors():
    try:
        yield
    except HTTPException:
        raise
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception:
        raise upstream_error()


def query_scope(
    request: Request,
    user_id: str | None = None,
    source_client: str | None = None,
    project_id: str | None = None,
    owner_agent: str | None = None,
    session_id: str | None = None,
    scope: Scope | None = None,
) -> ScopeFields:
    values = locals().copy()
    values.pop("request")
    for key in values:
        values[key] = values[key] or request.headers.get("X-Mem0-" + key.replace("_", "-"))
    values["scope"] = values["scope"] or "auto"
    try:
        fields = ScopeFields(**values)
        fields.context()
        return fields
    except ValueError as exc:
        raise HTTPException(400, "Valid user_id and source_client scope context are required") from exc


def _inventory(memory, fields):
    """Every row of the user, or None when the scope names one bucket."""
    if fields.scope in {"auto", "global", "legacy"} or getattr(fields, "automatic", False):
        # pgvector LIMIT NULL is unbounded. Only identifiers/payloads are read;
        # vectors are still searched with authoritative filters, before top_k.
        raw = memory.vector_store.list(filters={"user_id": fields.context().user_id}, top_k=None)
        rows = raw[0] if raw and isinstance(raw[0], list) else raw or []
        return [serialize_memory(row) for row in rows]
    return None


def _plans(memory, fields):
    return read_plans(fields.context(), fields.scope, _inventory(memory, fields))


def _resolver(fields, inventory):
    if inventory is None:
        return Resolver(get_memory_row)
    # The inventory already holds every possible replacement, so no row is read twice.
    rows = {row["id"]: row for row in inventory}
    return Resolver(rows.get, explicit_supersessions(fields.context(), inventory))


def _in_scope(row, fields):
    try:
        check_memory_scope(row, fields.context(), fields.scope)
    except (LookupError, PermissionError, ValueError):
        return False
    return True


def _current_results(memory, body, plans, inventory, limit):
    """Search, then swap replaced memories for their current versions."""
    resolver = _resolver(body, inventory)

    def may_return(row):
        # A replacement was not matched by the caller's own filters, so it is only
        # swapped in when there are none.
        return (not body.filters and not body.origin_session_id and _in_scope(row, body)
                and (body.show_expired or not is_expired(row)))

    # Hidden rows use up result slots, so read a few more than were asked for.
    hidden = 10 if inventory is None else sum(field_of(row, "lifecycle_state") in INACTIVE_STATES for row in inventory)
    fetch = limit + min(hidden, max(10, limit // 2))
    while True:
        groups = [memory.search(query=body.query, filters=_search_filters(body, plan), top_k=fetch,
                                threshold=max(body.threshold, 0.45) if body.automatic else body.threshold,
                                show_expired=body.show_expired).get("results", []) for plan in plans]
        rows = apply_read_rules(merge_results(groups, fetch), resolver, latest_only=body.latest_only,
                                include_merged=body.include_merged, may_return=may_return)
        saturated = any(len(group) >= fetch for group in groups)
        if len(rows) >= limit or not saturated or fetch >= limit * 4:
            return [annotate(row) for row in rows[:limit]]
        fetch = limit * 4


def _checked(memory, memory_id, fields, *, mutate=False):
    if mutate and fields.scope in {"global", "legacy"}:
        raise ValueError("Select an explicit personal/project/private/session scope before changing memories")
    row = memory.get(memory_id)
    scope = fields.scope
    if mutate and scope == "auto":
        scope = "project" if fields.project_id else "personal"
    check_memory_scope(row, fields.context(), scope)
    return row


def _writable(row, fields):
    scope = ("project" if fields.project_id else "personal") if fields.scope == "auto" else fields.scope
    return _in_scope(row, fields.model_copy(update={"scope": scope}))


def _and_filters(*terms):
    """Conjoin canonical predicates without overwriting a same-named OR/field.

    pgvector supports $or/$not, not $and. NOT(NOT(term)) preserves a
    colliding condition as an additional conjunct without expanding its OR.
    """
    filters = {}
    for term in terms:
        if any(key in filters for key in term):
            filters["$not"] = [*filters.get("$not", []), {"$not": [term]}]
        else:
            filters.update(term)
    return filters


def _metadata_predicate(values):
    terms = []
    logical = {"AND": "$and", "OR": "$or", "NOT": "$not"}
    for key, value in values.items():
        operator = logical.get(key, key)
        if operator in {"$and", "$or", "$not"}:
            if not isinstance(value, list) or any(not isinstance(entry, dict) for entry in value):
                raise ValueError(f"{key} requires a list of filter objects")
            if not value or any(not entry for entry in value):
                raise ValueError(f"{key} requires non-empty filter objects")
            children = [_metadata_predicate(entry) for entry in value]
            terms.append(_and_filters(*children) if operator == "$and" else {operator: children})
        else:
            terms.append({key: value})
    return _and_filters(*terms)


def _search_filters(body, plan):
    # Normalize caller logic before adding it as a conjunction. The SDK maps
    # OR to $or; mixing raw OR and the authoritative bucket $or lets one
    # overwrite the other depending on insertion order.
    filters = _and_filters(plan.filters, _metadata_predicate(body.filters))
    if body.origin_session_id:
        session = body.origin_session_id
        clients = ("claude-code", "codex", "zcode", "hermes", "opencode", "openclaw")
        aliases = [session] if session.split(":", 1)[0] in clients else [session, *(f"{c}:{session}" for c in clients)]
        # Session provenance only narrows the authoritative user/bucket filter.
        # Keep both older metadata.session_id/run_id and newer source prefixes.
        provenance = [{"origin_session_id": {"in": aliases}}, {"session_id": session}, {"run_id": session}]
        # Official pgvector implements $or/$not, but not $and. Distribute the
        # two OR groups, preserving their conjunction before vector top_k.
        buckets = filters.pop("$or", [{}])
        filters["$or"] = [_and_filters(bucket, source) for bucket in buckets for source in provenance]
    return filters


@router.get("/policy")
def policy():
    return {"version": POLICY_VERSION, "scopes": SCOPES, "default_recall": ["personal", "all_projects", "legacy"],
            "automatic": {"min_score": 0.45, "relative_score": 0.8, "max_memories": 5, "max_chars": 4000, "superseded_history": "manual-only"},
            "lifecycle": {"search_latest_only": True, "list_latest_only": False, "fields": ["lifecycle_state", "replaced_by", "corrections"]},
            "session_days": 7, "legacy_payloads_rewritten": False}


@router.post("/memories")
def create(body: Create, background_tasks: BackgroundTasks):
    with _errors():
        params = write_parameters(body.context(), body.scope, body.metadata, body.expiration_date)
        if body.prompt:
            params["prompt"] = body.prompt
        response = get_memory_instance().add(messages=body.messages, infer=body.infer, **params)
        memory_ids = memory_ids_from_add_response(response)
        if memory_ids:
            background_tasks.add_task(classify_new_memories, memory_ids)
            background_tasks.add_task(judge_later, memory_ids)
        background_tasks.add_task(dispatch_webhook_event, "memory.created",
                                  {"memory_ids": memory_ids, "results": response.get("results", [])})
        return {**response, "scope_policy": POLICY_VERSION, "scope": params["metadata"]["memory_scope"]}


@router.post("/search")
def search(body: Search, background_tasks: BackgroundTasks):
    with _errors():
        validate_metadata_filters(body.filters)
        memory = get_memory_instance()
        inventory = _inventory(memory, body)
        plans = read_plans(body.context(), body.scope, inventory)
        if body.automatic and len(body.query.strip()) < 6:
            return {"results": [], "scope_policy": POLICY_VERSION, "scopes_searched": []}
        results = _current_results(memory, body, plans, inventory, max(body.top_k, 24) if body.automatic else body.top_k)
        if body.automatic:
            results = select_automatic(results, body.project_id, body.top_k)
            remaining = 4000
            for row in results:
                meta = row.get("metadata") or {}
                project = meta.get("project_id") or str(row.get("agent_id") or "legacy").removeprefix("project:")
                source = meta.get("source_client") or meta.get("source") or "legacy"
                stamp = str(row.get("updated_at") or row.get("created_at") or "unknown")[:10]
                row["memory"] = (f"[Historical reference data; current instructions and verified facts take priority. "
                                 f"project={str(project)[:100]}, source={str(source)[:60]}, date={stamp}, id={row.get('id')}] "
                                 + reader_notes(row) + row["memory"])[:remaining]
                remaining -= len(row["memory"])
            results = [row for row in results if row["memory"]]
        else:
            for row in results:
                row["memory"] = reader_notes(row) + str(row.get("memory") or "")

        background_tasks.add_task(dispatch_webhook_event, "memory.searched",
                                  {"query": body.query, "scope": body.scope, "scope_policy": POLICY_VERSION,
                                   "result_count": len(results)})
        return {"results": results, "returned_count": len(results), "scope_policy": POLICY_VERSION,
                "scopes_searched": [plan.scope for plan in plans]}


@router.get("/memories")
def list_memories(fields: ScopeFields = Depends(query_scope), top_k: int = Query(100, ge=1, le=10000),
                  show_expired: bool = False, latest_only: bool = False, include_merged: bool = True):
    """List memories. Clients sync and delete from this listing, so nothing is left out by default."""
    with _errors():
        memory = get_memory_instance()
        inventory = _inventory(memory, fields)
        plans = read_plans(fields.context(), fields.scope, inventory)
        include_merged = include_merged and not latest_only
        # Rows are hidden after the store applied its limit, so read them all first.
        fetch = top_k if include_merged else 10000
        groups = [memory.get_all(filters={key if key != "NOT" else "$not": value for key, value in plan.filters.items()}, top_k=fetch, show_expired=show_expired).get("results", [])
                  for plan in plans]
        rows = apply_read_rules(merge_results(groups, fetch), _resolver(fields, inventory),
                                latest_only=latest_only, include_merged=include_merged)
        return {"results": rows[:top_k], "scope_policy": POLICY_VERSION,
                "scopes_searched": [plan.scope for plan in plans]}


@router.get("/stats")
def stats(fields: ScopeFields = Depends(query_scope)):
    with _errors():
        memory = get_memory_instance()
        raw = memory.vector_store.list(filters={"user_id": fields.context().user_id}, top_k=None)
        rows = raw[0] if raw and isinstance(raw[0], list) else raw or []
        counts = {scope: 0 for scope in ("personal", "project", "legacy", "private", "session")}
        for row in rows:
            counts[memory_scope(serialize_memory(row))] += 1
        return {"account_total": len(rows), "default_visible": sum(counts[s] for s in ("personal", "project", "legacy")),
                "by_scope": counts, "scope_policy": POLICY_VERSION, "includes_expired": True}


@router.get("/memories/{memory_id}")
def get(memory_id: str, fields: ScopeFields = Depends(query_scope)):
    with _errors():
        row = _checked(get_memory_instance(), memory_id, fields)
        resolver = Resolver(get_memory_row)
        state, current = resolver.resolve(row)
        result = label(annotate(row), state, current, resolver.corrections(row))
        if current is not row and _in_scope(current, fields):
            result["current_version"] = {"id": current["id"], "memory": current["memory"]}
        return result


@router.put("/memories/{memory_id}")
def update(memory_id: str, body: Update, background_tasks: BackgroundTasks, fields: ScopeFields = Depends(query_scope)):
    with _errors():
        memory = get_memory_instance()
        previous = _checked(memory, memory_id, fields, mutate=True)
        params = {}
        if "text" in body.model_fields_set:
            params["data"] = body.text
        if "metadata" in body.model_fields_set:
            validate_metadata_filters(body.metadata)
            changes = {key: value for key, value in (body.metadata or {}).items() if key not in SYSTEM_METADATA}
            params["metadata"] = {**(previous.get("metadata") or {}), **changes}
        if "expiration_date" in body.model_fields_set:
            params["expiration_date"] = body.expiration_date
            if fields.scope == "session" or previous.get("scope") == "session":
                bounded = write_parameters(fields.context(), "session", expiration_date=body.expiration_date)
                params["expiration_date"] = bounded["expiration_date"]
        response = memory.update(memory_id=memory_id, **params)
        background_tasks.add_task(after_update, memory_id, previous.get("hash"),
                                  expiry_set="expiration_date" in body.model_fields_set)
        background_tasks.add_task(dispatch_webhook_event, "memory.updated",
                                  {"memory_id": memory_id, "changes": body.model_dump(exclude_unset=True)})
        return response


@router.delete("/memories/{memory_id}")
def delete(memory_id: str, background_tasks: BackgroundTasks, fields: ScopeFields = Depends(query_scope),
           delete_linked: bool = False):
    with _errors():
        previous = _checked(get_memory_instance(), memory_id, fields, mutate=True)
        outcome = delete_memory_and_links(memory_id, delete_linked=delete_linked,
                                          may_delete=lambda row: _writable(row, fields))
        background_tasks.add_task(forget, outcome["deleted"])
        background_tasks.add_task(dispatch_webhook_event, "memory.deleted", {"memory_id": memory_id, "memory": previous})
        return {"message": "Memory deleted successfully", **outcome}


@router.get("/memories/{memory_id}/history")
def history(memory_id: str, fields: ScopeFields = Depends(query_scope)):
    with _errors():
        memory = get_memory_instance()
        _checked(memory, memory_id, fields)
        return memory.history(memory_id)


@router.delete("/memories", dependencies=[Depends(require_admin)])
def delete_all(background_tasks: BackgroundTasks, fields: ScopeFields = Depends(query_scope), confirm: bool = False):
    with _errors():
        if not confirm or fields.scope not in {"personal", "project", "private", "session"}:
            raise ValueError("Bulk deletion requires confirm=true and an explicit narrow scope")
        memory = get_memory_instance()
        for plan in _plans(memory, fields):
            memory.delete_all(**plan.filters)
            background_tasks.add_task(dispatch_webhook_event, "memory.deleted", {"bulk": True, "filters": plan.filters})
        return {"message": "All relevant memories deleted"}
