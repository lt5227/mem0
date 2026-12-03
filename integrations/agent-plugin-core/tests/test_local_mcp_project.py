"""An optional local project selector must not narrow default global recall."""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def server(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    monkeypatch.setenv("MEM0_TELEMETRY", "false")
    monkeypatch.setenv("HOME", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"mode": "self-hosted", "user_id": "owner"}))
    monkeypatch.setenv("MEM0_SETTINGS_FILE", str(settings))
    monkeypatch.setenv("MEM0_CONNECTION_FILE", str(tmp_path / "no-connection.json"))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "python"))
    names = ("memory_core", "local_backend", "telemetry", "mcp_server", "_harness_id")
    saved = {name: sys.modules.pop(name, None) for name in names}
    try:
        module = importlib.import_module("mcp_server")
        core = importlib.import_module("memory_core")
        core.configure_harness("codex")
        repo = core.RepoContext("/tmp/current", "/tmp/current", "local:/tmp/current", "current-project", "main", "",
                                "current-project-hash")
        monkeypatch.setattr(module, "resolve_repo", lambda cwd: repo)
        calls = []
        monkeypatch.setattr(core.local_backend, "request", lambda method, path, payload=None, **kwargs:
                            (calls.append(payload) or {"results": []}, 0, 0))
        yield module, calls
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if saved[name] is not None:
                sys.modules[name] = saved[name]


def test_local_mcp_keeps_default_global_and_can_explicitly_select_another_project(server):
    module, calls = server
    module.call_search_memories({"query": "accepted constraint"})
    assert calls[-1]["scope"] == "global"
    assert calls[-1]["project_id"] == "current-project"
    module.call_search_memories({"query": "accepted constraint", "project_id": " another-project "})
    assert calls[-1]["scope"] == "project"
    assert calls[-1]["project_id"] == "another-project"
    assert calls[-1]["user_id"] == "owner"


def test_platform_project_selector_returns_clear_tool_error(server, monkeypatch):
    module, calls = server
    monkeypatch.setenv("MEM0_MODE", "platform")
    response = module.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "search_memories", "arguments": {"query": "accepted constraint", "project_id": "other"},
    }})
    assert response["result"]["isError"] is True
    assert "self-hosted" in response["result"]["content"][0]["text"]
    assert calls == []


@pytest.mark.parametrize("project", [42, "", " ", "*", "bad\nproject", "a" * 513])
def test_project_selector_rejects_invalid_identifiers(server, project):
    module, _ = server
    with pytest.raises(module.ToolInputError, match="project_id"):
        module.call_search_memories({"query": "accepted constraint", "project_id": project})


@pytest.mark.parametrize("fail_second_batch", [False, True])
def test_local_batches_renew_the_official_handoff_lease_even_when_a_request_fails(
    server, tmp_path, monkeypatch, fail_second_batch,
):
    import time

    module, _ = server
    core = importlib.import_module("memory_core")
    repo = module.resolve_repo(None)
    monkeypatch.setattr(core, "resolve_repo", lambda cwd: repo)
    monkeypatch.setattr(core, "extraction_message_batches", lambda messages: [
        [{"role": "user", "content": "first accepted constraint"}],
        [{"role": "user", "content": "second accepted constraint"}],
    ])
    handoff = tmp_path / "flush.running"
    handoff.write_text("{}")
    stale = time.time() - 400
    os.utime(handoff, (stale, stale))
    monkeypatch.setenv("MEM0_CODE_HANDOFF_PATH", str(handoff))
    observed = []

    def request(method, path, payload=None, **kwargs):
        assert time.time() - handoff.stat().st_mtime < 2
        observed.append(payload["metadata"]["capture_batch"])
        os.utime(handoff, (stale, stale))
        if fail_second_batch and len(observed) == 2:
            raise OSError("fixture outage")
        return {"results": [{"id": "saved", "event": "ADD"}]}, 0, 0

    monkeypatch.setattr(core.local_backend, "request", request)
    store = core.EvidenceStore()
    try:
        core.record_user_prompt(store, {"cwd": repo.cwd, "session_id": "lease-session", "prompt": "accepted decision"})
        result = core.flush_session(store, {"cwd": repo.cwd, "session_id": "lease-session"}, "session-end")
        assert result["status"] == ("error" if fail_second_batch else "semantic-succeeded")
        assert observed == [0, 1]
        assert time.time() - handoff.stat().st_mtime < 2
    finally:
        store.close()
