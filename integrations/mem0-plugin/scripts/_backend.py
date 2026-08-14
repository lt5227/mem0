"""Backend configuration and request-shape compatibility for the Mem0 plugin.

The official plugin speaks the Mem0 Platform v3 API, whose project scope is
named ``app_id``.  The self-hosted FastAPI server exposes the OSS entity model
(``user_id``, ``agent_id``, ``run_id``).  This module keeps the plugin-facing
contract stable and translates ``app_id`` to ``agent_id=project:<app_id>`` only
at the self-hosted HTTP boundary.
"""

from __future__ import annotations

import os
from typing import Any

PLATFORM_API_URL = "https://api.mem0.ai"
SELF_HOSTED_API_URL = "http://127.0.0.1:8888"
PROJECT_AGENT_PREFIX = "project:"


def _setting(name: str, default: Any = None) -> Any:
    try:
        from load_settings import load_settings

        return load_settings().get(name, default)
    except (ImportError, OSError, ValueError):
        return default


def normalize_mode(value: str | None) -> str:
    normalized = (value or "").strip().lower().replace("_", "-")
    if normalized in {"self-hosted", "selfhosted", "local", "oss"}:
        return "self-hosted"
    return "platform"


def resolve_mode() -> str:
    value = (
        os.environ.get("MEM0_MODE")
        or os.environ.get("CLAUDE_PLUGIN_OPTION_MODE")
        or _setting("mode", "platform")
    )
    return normalize_mode(str(value))


def is_self_hosted() -> bool:
    return resolve_mode() == "self-hosted"


def resolve_api_url() -> str:
    value = (
        os.environ.get("MEM0_API_URL")
        or os.environ.get("CLAUDE_PLUGIN_OPTION_API_URL")
        or _setting("api_url", "")
    )
    if value:
        return str(value).rstrip("/")
    return SELF_HOSTED_API_URL if is_self_hosted() else PLATFORM_API_URL


def is_configured(api_key: str = "") -> bool:
    """Self-hosted servers may run without auth; Platform always needs a key."""
    return is_self_hosted() or bool(api_key)


def auth_headers(api_key: str = "", *, json_content: bool = True) -> dict[str, str]:
    headers: dict[str, str] = {}
    if json_content:
        headers["Content-Type"] = "application/json"
    if api_key:
        if is_self_hosted():
            headers["X-API-Key"] = api_key
        else:
            headers["Authorization"] = f"Token {api_key}"
    return headers


def endpoint(operation: str, memory_id: str = "") -> str:
    base = resolve_api_url()
    if is_self_hosted():
        paths = {
            "add": "/memories",
            "search": "/search",
            "list": "/memories",
            "get": f"/memories/{memory_id}",
            "update": f"/memories/{memory_id}",
            "delete": f"/memories/{memory_id}",
            "delete_all": "/memories",
            "history": f"/memories/{memory_id}/history",
        }
    else:
        paths = {
            "add": "/v3/memories/add/",
            "search": "/v3/memories/search/",
            "list": "/v3/memories/",
            "get": f"/v1/memories/{memory_id}/",
            "update": f"/v1/memories/{memory_id}/",
            "delete": f"/v1/memories/{memory_id}/",
            "delete_all": "/v1/memories/",
            "history": f"/v1/memories/{memory_id}/history/",
        }
    return f"{base}{paths[operation]}"


def project_agent_id(project_id: str) -> str:
    if not project_id or project_id == "*":
        return project_id
    if project_id.startswith(PROJECT_AGENT_PREFIX):
        return project_id
    return f"{PROJECT_AGENT_PREFIX}{project_id}"


def project_id_from_agent(agent_id: str) -> str:
    if agent_id.startswith(PROJECT_AGENT_PREFIX):
        return agent_id[len(PROJECT_AGENT_PREFIX) :]
    return agent_id


def adapt_filters(filters: Any) -> Any:
    """Recursively map Platform ``app_id`` filter keys to OSS ``agent_id``."""
    if not is_self_hosted():
        return filters
    if isinstance(filters, list):
        return [adapt_filters(item) for item in filters]
    if not isinstance(filters, dict):
        return filters

    and_clauses = filters.get("AND")
    if isinstance(and_clauses, list):
        flattened: dict[str, Any] = {}
        for clause in and_clauses:
            adapted_clause = adapt_filters(clause)
            if not isinstance(adapted_clause, dict):
                continue
            for key, value in adapted_clause.items():
                if key in flattened and flattened[key] != value:
                    raise ValueError(f"Self-hosted Mem0 cannot flatten conflicting filter values for {key}.")
                flattened[key] = value
        for key, value in filters.items():
            if key != "AND":
                flattened.update(adapt_filters({key: value}))
        return flattened

    if "OR" in filters:
        raise ValueError("Self-hosted Mem0 does not support Platform OR filters through this plugin.")

    adapted: dict[str, Any] = {}
    for key, value in filters.items():
        if key == "metadata" and isinstance(value, dict):
            # OSS vector payloads store user metadata as top-level fields.
            adapted.update(adapt_filters(value))
            continue
        if key == "app_id":
            key = "agent_id"
            if isinstance(value, str):
                value = project_agent_id(value)
            elif isinstance(value, dict):
                value = {
                    op: project_agent_id(item) if isinstance(item, str) else item
                    for op, item in value.items()
                }
        adapted[key] = adapt_filters(value)
    return adapted


def adapt_add_payload(payload: dict[str, Any]) -> dict[str, Any]:
    adapted = dict(payload)
    if not is_self_hosted():
        return adapted
    project_id = adapted.pop("app_id", "")
    if project_id and not adapted.get("agent_id"):
        adapted["agent_id"] = project_agent_id(str(project_id))
    text = adapted.pop("text", None)
    if text is not None and not adapted.get("messages"):
        adapted["messages"] = [{"role": "user", "content": str(text)}]
    return adapted


def adapt_search_payload(payload: dict[str, Any]) -> dict[str, Any]:
    adapted = dict(payload)
    if not is_self_hosted():
        return adapted
    adapted["filters"] = adapt_filters(adapted.get("filters") or {})
    adapted.pop("rerank", None)
    if "page_size" in adapted and "top_k" not in adapted:
        adapted["top_k"] = adapted.pop("page_size")
    return adapted


def extract_self_hosted_scope(filters: Any) -> dict[str, str]:
    """Extract entity equality filters for self-hosted GET/DELETE endpoints."""
    adapted = adapt_filters(filters or {})
    scope: dict[str, str] = {}

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if not isinstance(value, dict):
            return
        for key, item in value.items():
            if key in {"user_id", "agent_id", "run_id"} and isinstance(item, str) and item != "*":
                scope[key] = item
            else:
                visit(item)

    visit(adapted)
    return scope


def normalize_response(value: Any) -> Any:
    """Expose self-hosted project scopes under the Platform-compatible app_id."""
    if not is_self_hosted():
        return value
    if isinstance(value, list):
        return [normalize_response(item) for item in value]
    if not isinstance(value, dict):
        return value
    normalized = {key: normalize_response(item) for key, item in value.items()}
    agent_id = normalized.get("agent_id")
    if isinstance(agent_id, str) and agent_id.startswith(PROJECT_AGENT_PREFIX):
        normalized["app_id"] = project_id_from_agent(agent_id)
    return normalized
