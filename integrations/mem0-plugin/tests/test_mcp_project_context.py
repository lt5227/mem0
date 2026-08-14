"""Regression tests for request-scoped MCP project resolution."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

# Import during collection, before setup_coding_categories' legacy bootstrap
# adds the plugin runtime's interpreter-specific site-packages to sys.path.
import mcp_server  # noqa: E402


class FakeSession:
    def __init__(self, roots: list[str] | None):
        capability = object() if roots is not None else None
        self.client_params = SimpleNamespace(capabilities=SimpleNamespace(roots=capability))
        self._roots = roots or []
        self.list_roots_calls = 0

    async def list_roots(self):
        self.list_roots_calls += 1
        return SimpleNamespace(roots=[SimpleNamespace(uri=uri) for uri in self._roots])


def fake_context(roots: list[str] | None):
    return SimpleNamespace(session=FakeSession(roots))


def test_file_uri_to_path_decodes_workspace_names(tmp_path):
    workspace = tmp_path / "project with spaces"
    workspace.mkdir()

    assert mcp_server._file_uri_to_path(workspace.as_uri()) == str(workspace)
    assert mcp_server._file_uri_to_path("https://example.com/project") is None


@pytest.mark.asyncio
async def test_request_project_id_uses_client_workspace_root(tmp_no_git):
    workspace = tmp_no_git / "actual-workspace"
    workspace.mkdir()
    ctx = fake_context([workspace.as_uri()])

    assert await mcp_server._request_project_id(ctx) == "actual-workspace"
    assert ctx.session.list_roots_calls == 1


@pytest.mark.asyncio
async def test_explicit_project_id_wins_without_requesting_roots(tmp_no_git, monkeypatch):
    workspace = tmp_no_git / "actual-workspace"
    workspace.mkdir()
    ctx = fake_context([workspace.as_uri()])
    monkeypatch.setenv("MEM0_PROJECT_ID", "shared-project")

    assert await mcp_server._request_project_id(ctx) == "shared-project"
    assert ctx.session.list_roots_calls == 0


@pytest.mark.asyncio
async def test_request_project_id_falls_back_for_clients_without_roots(monkeypatch):
    ctx = fake_context(None)
    monkeypatch.setattr(mcp_server, "resolve_project_id", lambda cwd=None: f"fallback:{cwd}")

    assert await mcp_server._request_project_id(ctx) == "fallback:None"


@pytest.mark.asyncio
async def test_search_defaults_to_request_workspace_scope(tmp_no_git, monkeypatch):
    workspace = tmp_no_git / "request-project"
    workspace.mkdir()
    captured = {}

    async def fake_request(method, operation, **kwargs):
        captured.update({"method": method, "operation": operation, **kwargs})
        return {"results": []}

    monkeypatch.setattr(mcp_server, "_request", fake_request)
    monkeypatch.setattr(mcp_server, "adapt_search_payload", lambda payload: payload)
    monkeypatch.setattr(mcp_server, "resolve_user_id", lambda: "alice")

    await mcp_server.search_memories("decisions", ctx=fake_context([workspace.as_uri()]))

    assert captured["json"]["filters"] == {
        "AND": [{"user_id": "alice"}, {"app_id": "request-project"}]
    }


def test_context_parameter_is_not_exposed_in_tool_schemas():
    for tool_name in ("add_memory", "search_memories", "get_memories", "delete_all_memories"):
        parameters = mcp_server.mcp._tool_manager._tools[tool_name].parameters
        assert "ctx" not in parameters.get("properties", {})
