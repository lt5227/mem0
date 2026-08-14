#!/usr/bin/env python3
"""Backend-neutral stdio MCP server bundled with the Mem0 plugin."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx
from mcp.server.fastmcp import Context, FastMCP

from _backend import (
    adapt_add_payload,
    adapt_search_payload,
    auth_headers,
    endpoint,
    extract_self_hosted_scope,
    is_self_hosted,
    normalize_response,
    resolve_api_url,
    resolve_mode,
)
from _identity import resolve_api_key, resolve_user_id
from _project import resolve_project_id
from _sensitive import protect_payload

TIMEOUT_SECONDS = float(os.environ.get("MEM0_TIMEOUT_SECONDS", "60"))
CLIENT_NAME = os.environ.get("MEM0_CLIENT_NAME") or os.environ.get("MEM0_PLATFORM") or "plugin"

mcp = FastMCP(
    "mem0",
    instructions=(
        "Persistent memory for coding workflows. Search relevant memories before substantial tasks. "
        "Store durable preferences, decisions, conventions, and validated learnings. Never store secrets, "
        "credentials, access tokens, private keys, or sensitive personal data."
    ),
)


async def _request(
    method: str,
    operation: str,
    *,
    memory_id: str = "",
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> Any:
    api_key = resolve_api_key()
    url = endpoint(operation, memory_id)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            response = await client.request(method, url, headers=auth_headers(api_key), json=json, params=params)
            response.raise_for_status()
            if not response.content:
                return {"status": "SUCCEEDED"}
            return normalize_response(response.json())
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text
        raise RuntimeError(f"Mem0 API returned HTTP {exc.response.status_code}: {detail}") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Cannot reach Mem0 {resolve_mode()} backend at {resolve_api_url()}: {exc}") from exc


def _file_uri_to_path(uri: object) -> str | None:
    """Convert an MCP file root URI into a local path."""
    parsed = urlparse(str(uri))
    if parsed.scheme != "file":
        return None

    path = unquote(parsed.path)
    if parsed.netloc and parsed.netloc != "localhost":
        path = f"//{parsed.netloc}{path}"
    if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return os.path.abspath(path) if path else None


async def _request_project_id(ctx: Context) -> str:
    """Resolve project scope from the calling MCP client's workspace roots.

    Plugin MCP processes are launched from the plugin cache so their process
    cwd is not the user's workspace. MCP roots carry the request's actual
    workspace context and keep Claude Code and Codex on the same app_id.
    """
    if os.environ.get("MEM0_PROJECT_ID", "").strip():
        return resolve_project_id()

    try:
        client_params = ctx.session.client_params
        capabilities = client_params.capabilities if client_params else None
        if capabilities is not None and capabilities.roots is not None:
            roots = await ctx.session.list_roots()
            for root in roots.roots:
                workspace = _file_uri_to_path(root.uri)
                if workspace and os.path.isdir(workspace):
                    return resolve_project_id(workspace)
    except Exception:
        # Older clients may advertise or partially implement roots. Preserve
        # compatibility by falling back to the configured process context.
        pass

    return resolve_project_id()


async def _identity(user_id: str | None, app_id: str | None, ctx: Context) -> tuple[str, str]:
    project_id = app_id or await _request_project_id(ctx)
    return user_id or resolve_user_id(), project_id


@mcp.tool()
async def add_memory(
    text: str | None = None,
    messages: list[dict[str, Any]] | None = None,
    user_id: str | None = None,
    app_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    infer: bool = True,
    expiration_date: str | None = None,
    *,
    ctx: Context,
) -> Any:
    """Store a durable memory, scoped to a user and project by default."""
    resolved_user, resolved_project = await _identity(user_id, app_id, ctx)
    if not messages:
        if not text:
            raise ValueError("Provide text or messages.")
        messages = [{"role": "user", "content": text}]
    combined_metadata = {"source": CLIENT_NAME}
    if metadata:
        combined_metadata.update(metadata)
    payload: dict[str, Any] = {
        "messages": messages,
        "user_id": resolved_user,
        "app_id": resolved_project,
        "metadata": combined_metadata,
        "infer": infer,
    }
    if agent_id:
        payload["agent_id"] = agent_id
    if run_id:
        payload["run_id"] = run_id
    if expiration_date:
        payload["expiration_date"] = expiration_date
    payload = adapt_add_payload(protect_payload(payload))
    result = await _request("POST", "add", json=payload)
    if is_self_hosted() and isinstance(result, dict):
        rows = result.get("results") or []
        memory_id = rows[0].get("id", "") if rows and isinstance(rows[0], dict) else ""
        return {
            **result,
            "status": "SUCCEEDED",
            "event_id": f"local:{memory_id}" if memory_id else "local:completed",
        }
    return result


@mcp.tool()
async def search_memories(
    query: str,
    filters: dict[str, Any] | None = None,
    top_k: int = 10,
    threshold: float | None = None,
    rerank: bool = False,
    *,
    ctx: Context,
) -> Any:
    """Semantically search memories. Defaults to the current user and project."""
    if filters is None:
        project_id = await _request_project_id(ctx)
        filters = {
            "AND": [
                {"user_id": resolve_user_id()},
                {"app_id": project_id},
            ]
        }
    payload: dict[str, Any] = {"query": query, "filters": filters, "top_k": top_k}
    if threshold is not None:
        payload["threshold"] = threshold
    if rerank:
        payload["rerank"] = True
    return await _request("POST", "search", json=adapt_search_payload(payload))


@mcp.tool()
async def get_memories(
    filters: dict[str, Any] | None = None,
    page: int = 1,
    page_size: int = 100,
    *,
    ctx: Context,
) -> Any:
    """List memories for a user/project scope."""
    if filters is None:
        project_id = await _request_project_id(ctx)
        filters = {"AND": [{"user_id": resolve_user_id()}, {"app_id": project_id}]}
    if is_self_hosted():
        params: dict[str, Any] = extract_self_hosted_scope(filters)
        params["top_k"] = page_size
        return await _request("GET", "list", params=params)
    payload = {"filters": filters}
    return await _request("POST", "list", json=payload, params={"page": page, "page_size": page_size})


@mcp.tool()
async def get_memory(memory_id: str) -> Any:
    """Retrieve one memory by ID."""
    return await _request("GET", "get", memory_id=memory_id)


@mcp.tool()
async def update_memory(
    memory_id: str,
    text: str | None = None,
    metadata: dict[str, Any] | None = None,
    expiration_date: str | None = None,
) -> Any:
    """Update a memory's text, metadata, or expiration date."""
    payload: dict[str, Any] = {}
    if text is not None:
        payload["text"] = text
    if metadata is not None:
        payload["metadata"] = metadata
    if expiration_date is not None:
        payload["expiration_date"] = expiration_date
    payload = protect_payload(payload)
    return await _request("PUT", "update", memory_id=memory_id, json=payload)


@mcp.tool()
async def delete_memory(memory_id: str) -> Any:
    """Delete one memory by ID."""
    return await _request("DELETE", "delete", memory_id=memory_id)


@mcp.tool()
async def delete_all_memories(
    user_id: str | None = None,
    app_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    *,
    ctx: Context,
) -> Any:
    """Delete every memory in an explicit entity scope."""
    resolved_user, resolved_project = await _identity(user_id, app_id, ctx)
    if is_self_hosted():
        filters: dict[str, Any] = {"user_id": resolved_user}
        if agent_id:
            filters["agent_id"] = agent_id
        elif resolved_project:
            filters = adapt_search_payload({"filters": {**filters, "app_id": resolved_project}})["filters"]
        if run_id:
            filters["run_id"] = run_id
        return await _request("DELETE", "delete_all", params=extract_self_hosted_scope(filters))
    payload = {"user_id": resolved_user, "app_id": resolved_project}
    if run_id:
        payload["run_id"] = run_id
    return await _request("DELETE", "delete_all", params=payload)


@mcp.tool()
async def list_entities() -> Any:
    """List memory entity scopes. Self-hosted mode derives them from stored memories."""
    if not is_self_hosted():
        api_key = resolve_api_key()
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
                response = await client.get(f"{resolve_api_url()}/v1/entities/", headers=auth_headers(api_key))
                response.raise_for_status()
                return response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Unable to list Mem0 entities: {exc}") from exc
    result = await _request("GET", "list", params={"top_k": 1000})
    rows = result.get("results", []) if isinstance(result, dict) else result
    entities: dict[str, set[str]] = {"user_id": set(), "app_id": set(), "run_id": set()}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        for key in entities:
            value = row.get(key)
            if value:
                entities[key].add(str(value))
    return {key: sorted(values) for key, values in entities.items()}


@mcp.tool()
async def delete_entities(entity_type: str, entity_ids: list[str]) -> Any:
    """Delete selected user, agent, app, or run entities and their memories."""
    normalized_type = entity_type.strip().lower().removesuffix("_id")
    if normalized_type not in {"user", "agent", "app", "run"}:
        raise ValueError("entity_type must be user, agent, app, or run")
    if not entity_ids:
        raise ValueError("entity_ids cannot be empty")

    if is_self_hosted():
        key = {"user": "user_id", "agent": "agent_id", "app": "agent_id", "run": "run_id"}[normalized_type]
        deleted = []
        for entity_id in entity_ids:
            value = f"project:{entity_id}" if normalized_type == "app" else entity_id
            await _request("DELETE", "delete_all", params={key: value})
            deleted.append(entity_id)
        return {"status": "SUCCEEDED", "deleted": deleted, "entity_type": normalized_type}

    api_key = resolve_api_key()
    deleted = []
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            for entity_id in entity_ids:
                url = f"{resolve_api_url()}/v2/entities/{quote(normalized_type, safe='')}/{quote(entity_id, safe='')}/"
                response = await client.delete(url, headers=auth_headers(api_key, json_content=False))
                response.raise_for_status()
                deleted.append(entity_id)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Unable to delete Mem0 entities: {exc}") from exc
    return {"status": "SUCCEEDED", "deleted": deleted, "entity_type": normalized_type}


@mcp.tool()
async def get_event_status(event_id: str) -> Any:
    """Get asynchronous Platform write status; self-hosted writes are synchronous."""
    if is_self_hosted():
        memory_id = event_id.removeprefix("local:")
        return {"event_id": event_id, "status": "SUCCEEDED", "memory_id": memory_id}
    url = f"{resolve_api_url()}/v1/event/{quote(event_id, safe='')}/"
    api_key = resolve_api_key()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            response = await client.get(url, headers=auth_headers(api_key))
            response.raise_for_status()
            return response.json()
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Unable to read Mem0 event {event_id}: {exc}") from exc


if __name__ == "__main__":
    mcp.run(transport="stdio")
