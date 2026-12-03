"""The local transport must preserve upstream capture, identity and durable retries."""

from __future__ import annotations

import importlib
import json
import os
import sys
import urllib.error
from contextlib import closing
from pathlib import Path

import pytest


@pytest.fixture
def core(tmp_path, monkeypatch):
    monkeypatch.setenv("MEM0_TELEMETRY", "false")
    for name in list(os.environ):
        if name.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_")) and name != "MEM0_TELEMETRY":
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "python"))
    names = ("memory_core", "telemetry", "local_backend", "mcp_server", "_harness_id")
    saved = {name: sys.modules.pop(name, None) for name in names}
    try:
        module = importlib.import_module("memory_core")
        module.configure_harness("codex")
        settings = tmp_path / ".mem0" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"mode": "self-hosted", "api_url": "http://127.0.0.1:8888",
                                        "user_id": "owner", "default_scope": "auto"}))
        monkeypatch.setenv("MEM0_API_KEY", "local-test-key")
        yield module
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if saved[name] is not None:
                sys.modules[name] = saved[name]


def repo(core):
    return core.RepoContext("/tmp/project", "/tmp/project", "local:/tmp/project", "canonical-project",
                            "main", "abc", "official-hash", "src")


def test_existing_settings_select_local_and_preserve_user(core):
    assert core.local_backend.enabled()
    assert core.user_id() == "owner"
    assert core.search_scope() == "global"
    assert "global" in importlib.import_module("mcp_server").TOOL_SCHEMA["properties"]["scope"]["enum"]


@pytest.mark.parametrize("scope,expected", [(None, "global"), ("repo", "project"),
                                           ("dir", "project"), ("mine", "personal")])
def test_local_search_default_is_user_wide_but_selectors_remain_explicit(core, monkeypatch, scope, expected):
    captured = []

    def request(method, path, payload=None, **kwargs):
        captured.append((method, path, payload))
        return {"results": [{"id": "old-id", "memory": "legacy fact", "agent_id": "old-agent"}]}, 10, 10

    monkeypatch.setattr(core.local_backend, "request", request)
    result = core.search_memories(None, repo(core), None, "prior memory", scope=scope)
    assert result.succeeded and result.memories[0]["id"] == "old-id"
    method, path, payload = captured[0]
    assert (method, path) == ("POST", "/search")
    assert payload["scope"] == expected
    assert payload["user_id"] == "owner" and payload["project_id"] == "canonical-project"
    assert payload["source_client"] == "codex"
    assert payload["automatic"] is False
    assert "agent_id" not in payload
    assert payload["filters"] == ({"dirs": {"contains": "src"}} if scope == "dir" else {})


def test_automatic_recall_uses_shared_guardrails_and_session_provenance(core, monkeypatch):
    captured = []
    monkeypatch.setattr(core.local_backend, "request", lambda method, path, payload=None, **kw:
                        (captured.append(payload) or {"results": []}, 10, 10))
    with closing(core.EvidenceStore()) as store:
        core.search_memories(store, repo(core), "session-1", "earlier decision", operation="session-recall")
    assert captured[0]["automatic"] is True
    assert captured[0]["session_id"] == "session-1"


def test_sync_flush_retries_only_unacknowledged_batches_without_platform_polling(core, monkeypatch):
    project = repo(core)
    monkeypatch.setattr(core, "resolve_repo", lambda cwd: project)
    monkeypatch.setattr(core, "extraction_message_batches", lambda messages: [
        [{"role": "user", "content": "first"}], [{"role": "user", "content": "second"}],
    ])
    monkeypatch.setattr(core, "_wait_for_event", lambda *args: pytest.fail("local replies are synchronous"))
    calls = []

    def request(method, path, payload=None, **kwargs):
        calls.append(payload)
        if len(calls) == 2:
            raise urllib.error.URLError("temporary outage")
        return {"results": [{"id": f"memory-{len(calls)}", "event": "ADD"}],
                "scope_policy": "shared-v2"}, 10, 10

    monkeypatch.setattr(core.local_backend, "request", request)
    with closing(core.EvidenceStore()) as store:
        core.record_user_prompt(store, {"cwd": project.cwd, "session_id": "session-1", "prompt": "remember fact"})
        first = core.flush_session(store, {"cwd": project.cwd, "session_id": "session-1"}, "session-end")
        assert first["status"] == "error"
        assert store.flush_record(first["packet_id"])["status"] == "error"
        second = core.flush_session(store, {"cwd": project.cwd, "session_id": "session-1"}, "session-end")
        assert second["status"] == "semantic-succeeded"
        assert second["memory_count"] == 2
        assert core.flush_session(store, {"cwd": project.cwd, "session_id": "session-1"}, "session-end")["status"] == "nothing-to-flush"
    assert [row["messages"][0]["content"] for row in calls] == ["first", "second", "second"]
    assert all(row["user_id"] == "owner" and row["project_id"] == "canonical-project" for row in calls)
    assert all(row["scope"] == "project" and row["infer"] for row in calls)
    assert all("agent_id" not in row and "run_id" not in row for row in calls)
    assert calls[0]["session_id"] == "session-1"
    assert calls[0]["metadata"]["dirs"] == ["src"]
    assert "each kind's rules apply only to that kind" in calls[0]["prompt"]
    assert "unless accepted or completed" in calls[0]["prompt"]


def test_malformed_sync_response_does_not_acknowledge_or_drop_capture(core, monkeypatch):
    project = repo(core)
    monkeypatch.setattr(core, "resolve_repo", lambda cwd: project)
    monkeypatch.setattr(core.local_backend, "request", lambda *args, **kw: ({"detail": "failed"}, 10, 10))
    with closing(core.EvidenceStore()) as store:
        core.record_user_prompt(store, {"cwd": project.cwd, "session_id": "session-1", "prompt": "durable fact"})
        result = core.flush_session(store, {"cwd": project.cwd, "session_id": "session-1"}, "session-end")
        assert result["status"] == "error"
        assert not store.flush_record(result["packet_id"])["semantic_event_id"]


def test_local_wire_auth_uses_x_api_key_without_platform_token(core, monkeypatch):
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"results": []}'

    monkeypatch.setattr(core.local_backend.urllib.request, "urlopen", lambda req, timeout:
                        requests.append(req) or Response())
    payload = core.local_backend.context("canonical-project", "session-1", scope="project")
    core.local_backend.request("GET", "/memories", query=payload)
    request = requests[0]
    assert request.full_url.startswith("http://127.0.0.1:8888/v1/shared-memory/memories?")
    assert request.get_header("X-api-key") == "local-test-key"
    assert request.get_header("Authorization") is None


def test_auth_disabled_local_services_receive_no_empty_or_fabricated_credential(core, monkeypatch):
    monkeypatch.delenv("MEM0_API_KEY")
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"results": []}'

    monkeypatch.setattr(core.local_backend.urllib.request, "urlopen", lambda req, timeout:
                        requests.append(req) or Response())
    assert not core.api_key()
    assert core.search_memories(None, repo(core), None, "previous decision").succeeded
    assert core._doctor_mem0_authentication(repo(core))["ok"]
    assert all(request.get_header("X-api-key") is None for request in requests)


def test_keyless_self_hosted_flush_is_attempted_and_can_complete(core, monkeypatch):
    monkeypatch.delenv("MEM0_API_KEY")
    project = repo(core)
    monkeypatch.setattr(core, "resolve_repo", lambda cwd: project)
    monkeypatch.setattr(core.local_backend, "request", lambda *args, **kw: ({"results": []}, 1, 1))
    with closing(core.EvidenceStore()) as store:
        core.record_user_prompt(store, {"cwd": project.cwd, "session_id": "session-1", "prompt": "durable fact"})
        assert core.flush_session(store, {"cwd": project.cwd, "session_id": "session-1"}, "session-end")["status"] == "semantic-succeeded"


def test_local_key_profile_fallback_reads_literal_without_executing_shell(core, monkeypatch):
    monkeypatch.delenv("MEM0_API_KEY")
    (Path.home() / ".zshrc").write_text("export MEM0_API_KEY='profile-test-key' # comment\n")
    assert core.api_key() == "profile-test-key"
    (Path.home() / ".zshrc").write_text("export MEM0_API_KEY=$(dangerous-command)\n")
    assert not core.api_key()


def test_self_hosted_telemetry_defaults_off_and_never_resolves_keys_with_platform(core, monkeypatch):
    monkeypatch.delenv("MEM0_TELEMETRY")
    assert not core.telemetry.is_enabled()
    monkeypatch.setenv("MEM0_TELEMETRY", "true")
    monkeypatch.setattr(core.telemetry.urllib.request, "urlopen", lambda *args, **kw:
                        pytest.fail("local keys must not reach Platform authentication"))
    assert core.telemetry._resolve_email("local-test-key") == ""
    assert core.telemetry.resolve_distinct_id()[0]


def test_doctor_checks_local_route_instead_of_platform(core, monkeypatch):
    captured = []
    monkeypatch.setattr(core.local_backend, "request", lambda method, path, payload=None, **kw:
                        (captured.append((method, path, payload)) or {"results": []}, 1, 1))
    assert core._doctor_mem0_authentication(repo(core))["ok"]
    assert captured[0][0:2] == ("POST", "/search")


def test_forget_cannot_accidentally_delete_shared_project_memories(core, monkeypatch):
    monkeypatch.setattr(core.local_backend, "request", lambda *args, **kw:
                        pytest.fail("shared project removal requires the explicit flag"))
    assert core.forget_remote_repo(repo(core))["status"] == "error"


def test_connection_file_supplies_gui_credentials_without_profile_or_environment(core, monkeypatch):
    monkeypatch.delenv("MEM0_API_KEY")
    (Path.home() / ".mem0" / "connection.json").write_text(json.dumps({
        "mode": "self-hosted", "api_url": "http://127.0.0.1:9988", "user_id": "gui-owner", "api_key": "gui-key",
    }))
    assert core.api_key() == "gui-key"
    assert core.user_id() == "gui-owner"
    assert core.local_backend.api_url() == "http://127.0.0.1:9988"


@pytest.mark.parametrize("run_id,expected", [("session-1", "session-1"),
                                             ("claude-code:session-2", "claude-code:session-2")])
def test_run_id_is_a_narrowing_selector_without_identity_override(core, monkeypatch, run_id, expected):
    captured = []
    monkeypatch.setattr(core.local_backend, "request", lambda method, path, payload=None, **kw:
                        (captured.append(payload) or {"results": []}, 1, 1))
    assert core.search_memories(None, repo(core), None, "previous decision", run_id=run_id).succeeded
    assert captured[0]["origin_session_id"] == expected
    assert captured[0]["filters"] == {}
    assert captured[0]["scope"] == "global"


def test_existing_auto_flags_disable_automatic_io_without_disabling_explicit_search(core, monkeypatch):
    path = Path.home() / ".mem0" / "settings.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "auto_save": False, "auto_search": False}))
    calls = []
    monkeypatch.setattr(core.local_backend, "request", lambda method, path, payload=None, **kw:
                        (calls.append(path) or {"results": []}, 1, 1))
    with closing(core.EvidenceStore()) as store:
        result = core.flush_session(store, {"session_id": "session-1", "cwd": repo(core).cwd}, "session-end")
        assert result == {"status": "local-only", "reason": "auto-save-disabled"}
        assert not core.search_memories(store, repo(core), "session-1", "prior decisions").succeeded
    assert calls == []
    assert core.search_memories(None, repo(core), None, "prior decisions", operation="mcp-search").succeeded
    assert calls == ["/search"]


def test_optional_project_selector_narrows_without_changing_workspace_or_write_identity(core, monkeypatch):
    calls = []
    monkeypatch.setattr(core.local_backend, "request", lambda method, path, payload=None, **kw:
                        (calls.append(payload) or {"results": []}, 1, 1))
    workspace = repo(core)
    assert core.search_memories(None, workspace, None, "another project's decision", project_id="other-project").succeeded
    assert calls[0]["scope"] == "project" and calls[0]["project_id"] == "other-project"
    assert workspace.app_id == "canonical-project"
    monkeypatch.setenv("MEM0_MODE", "platform")
    with pytest.raises(ValueError, match="only by the self-hosted"):
        core.search_memories(None, workspace, None, "query", project_id="other-project")


@pytest.mark.parametrize("project_id", ["", "*", "partial*", "bad\nname", "x" * 513])
def test_project_selector_rejects_ambiguous_identifiers_before_io(core, monkeypatch, project_id):
    monkeypatch.setattr(core.local_backend, "request", lambda *args, **kw: pytest.fail("invalid project must not reach HTTP"))
    with pytest.raises(ValueError, match="project_id"):
        core.search_memories(None, repo(core), None, "query", project_id=project_id)
