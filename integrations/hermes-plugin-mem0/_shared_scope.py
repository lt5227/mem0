"""Optional shared HTTP transport for the bundled and standalone Hermes hosts."""

import json
import os
import re
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path

_context = ContextVar("mem0_shared_scope", default={})


def settings():
    try:
        return json.loads((Path.home() / ".mem0/settings.json").read_text())
    except (OSError, ValueError):
        return {}


def enabled():
    return (os.environ.get("MEM0_SCOPE_POLICY") or settings().get("scope_policy")) in {"shared-v1", "shared-v2"}


def project_id(workspace=None):
    if os.environ.get("MEM0_PROJECT_ID"):
        return os.environ["MEM0_PROJECT_ID"]
    cwd = str(Path(workspace or os.environ.get("MEM0_WORKSPACE") or os.getcwd()).resolve())
    try:
        mapping = json.loads((Path.home() / ".mem0/project_map.json").read_text())
    except (OSError, ValueError):
        mapping = {}
    paths = [key for key in mapping if key.startswith("/") and (cwd == key or cwd.startswith(key + "/"))]
    if paths:
        return mapping[max(paths, key=len)]
    try:
        remote = subprocess.run(["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True,
                                check=True, text=True).stdout.strip()
        mapped = mapping.get("remote:" + sha256(remote.encode()).hexdigest()[:16])
        if mapped:
            return mapped
        match = re.search(r"[:/]([^/:]+)/([^/:]+?)(?:\.git)?/?$", remote)
        return f"{match[1]}-{match[2]}" if match else None
    except (OSError, subprocess.CalledProcessError):
        return None


@contextmanager
def tool_context(values):
    token = _context.set(values or {})
    try:
        yield
    finally:
        _context.reset(token)


def adapt_request(backend, method, path, kwargs):
    if not enabled():
        return path, kwargs
    body = dict(kwargs.get("json") or {})
    filters = dict(body.pop("filters", {}) or {})
    values = _context.get()
    metadata = body.get("metadata") or {}
    context = {"user_id": body.get("user_id") or filters.pop("user_id", None) or settings().get("user_id"),
               "source_client": "hermes", "scope": values.get("scope") or "auto"}
    if path == "/search" and values.get("project_id") and not values.get("scope"):
        context["scope"] = "project"
    project = values.get("project_id") or getattr(backend, "_scope_project_id", None) or project_id()
    session = values.get("session_id") or metadata.get("session_id") or getattr(backend, "_scope_session_id", None)
    if project:
        context["project_id"] = project
    if session:
        context["session_id"] = session
    if values.get("owner_agent"):
        context["owner_agent"] = values["owner_agent"]
    filters.pop("agent_id", None)
    filters.pop("run_id", None)
    if method == "POST":
        body.pop("agent_id", None)
        body.pop("run_id", None)
        if path == "/search":
            body["filters"] = filters
            body["automatic"] = values.get("automatic", False)
        else:
            body.setdefault("metadata", {}).setdefault("type", "task_learning")
        kwargs["json"] = {**body, **context}
    else:
        kwargs["params"] = {**(kwargs.get("params") or {}), **context}
    return "/v1/shared-memory" + path, kwargs


def automatic_search(provider, query, backend):
    return automatic_search_call(provider._search, query, rerank=provider._rerank_default, backend=backend)


def automatic_search_call(search, *args, **kwargs):
    """Mark only lifecycle recall as automatic; preserve upstream call options."""
    with tool_context({**_context.get(), "automatic": True}):
        return search(*args, **kwargs)
