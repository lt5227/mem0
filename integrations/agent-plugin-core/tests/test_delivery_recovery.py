"""Local outages must not discard captures or consume the first useful recall."""

import importlib
import json
import os
import sys
import time
from pathlib import Path

import pytest


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "python"))
    names = ("memory_core", "hook_runner", "local_backend", "telemetry", "local_delivery")
    previous = {name: sys.modules.pop(name, None) for name in names}
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"mode": "self-hosted", "auto_save": True}))
    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    monkeypatch.setenv("MEM0_SETTINGS_FILE", str(settings))
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path / "data"))
    try:
        core = importlib.import_module("memory_core")
        hooks = importlib.import_module("hook_runner")
        yield core, hooks
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if previous[name] is not None:
                sys.modules[name] = previous[name]


def test_local_failed_packet_remains_retriable_after_five_failures(runtime):
    core, _ = runtime
    store = core.EvidenceStore()
    try:
        payload = {"cwd": os.getcwd(), "session_id": "outage", "prompt": "Durable project convention."}
        repo, session, _, _ = core.record_user_prompt(store, payload)
        packet, _ = store.prepare_flush(repo, session, "session-end")
        for _ in range(core.MAX_FLUSH_ATTEMPTS + 1):
            store.update_flush(packet, status="error", error="Connection refused")
        retry = store.prepare_flush(repo, session, "session-end")
        assert retry and retry[0] == packet
        assert store.flush_record(packet)["status"] != "gave-up"
    finally:
        store.close()


def test_old_local_handoff_is_not_deleted(runtime, monkeypatch):
    core, hooks = runtime
    path = core.data_dir() / "pending/old.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"hook_input":{"session_id":"old"},"reason":"session-end"}')
    os.utime(path, (time.time() - 9 * 86400,) * 2)
    selected = []
    monkeypatch.setattr(hooks, "_launch_handoff", lambda p: selected.append(p) or True)
    hooks.recover_pending_handoffs()
    assert path.exists() and path in selected


def test_short_first_prompt_does_not_disable_later_recall(runtime, monkeypatch):
    core, hooks = runtime
    calls = []
    result = core.MemorySearchResult(True, 0, 0, [])
    monkeypatch.setattr(hooks, "search_memories", lambda *a, **k: calls.append(a[3]) or result)
    store = core.EvidenceStore()
    try:
        hooks.first_prompt_memory_output(store, {"session_id": "short", "prompt": "hi"})
        hooks.first_prompt_memory_output(store, {"session_id": "short", "prompt": "Recall the previously confirmed release convention."})
        assert len(calls) == 1
    finally:
        store.close()


@pytest.mark.parametrize("harness", ["codex", "claude-code", "zcode"])
def test_local_prompt_recall_reports_every_result_and_preserves_context(runtime, monkeypatch, harness):
    core, hooks = runtime
    core.configure_harness(harness)
    memory = {"id": "m1", "memory": "A remembered fact."}
    results = iter([
        core.MemorySearchResult(True, 1, 0, [memory]),
        core.MemorySearchResult(True, 1, 1, []),
        core.MemorySearchResult(True, 0, 0, []),
        core.MemorySearchResult(False, 0, 0, [], "timeout"),
    ])
    calls = []
    monkeypatch.setattr(hooks, "search_memories", lambda *a, **k: calls.append(a[3]) or next(results))
    store = core.EvidenceStore()
    try:
        outputs = [hooks.first_prompt_memory_output(store, {"session_id": "s", "prompt": prompt})
                   for prompt in ["first question", "follow up", "hi", "retry"]]
        assert calls == ["first question", "follow up", "hi", "retry"]
        assert "匹配 1 条" in outputs[0]["systemMessage"]
        assert "A remembered fact" in outputs[0]["hookSpecificOutput"]["additionalContext"]
        assert "已提供过 1 条" in outputs[1]["systemMessage"]
        assert "匹配 0 条" in outputs[2]["systemMessage"]
        assert "请求超时" in outputs[3]["systemMessage"]
        if harness == "zcode":
            for output in outputs:
                context = output.get("hookSpecificOutput", {}).get("additionalContext", "")
                assert "请在本次回复最前面原样显示" not in context
                assert output["systemMessage"] not in context
    finally:
        store.close()


@pytest.mark.parametrize("harness", ["codex", "claude-code", "zcode"])
def test_startup_reports_identity_and_search_failure(runtime, monkeypatch, harness):
    core, hooks = runtime
    core.configure_harness(harness)
    monkeypatch.setattr(hooks.local_backend, "request", lambda *a, **k: ({"default_visible": 0, "account_total": 0}, 0, 0))
    monkeypatch.setattr(hooks, "search_memories", lambda *a, **k: core.MemorySearchResult(False, 0, 0, [], "timeout"))
    store = core.EvidenceStore()
    try:
        output = hooks.local_session_output(store, {"session_id": "s", "cwd": os.getcwd()})
        assert "user=" in output["systemMessage"] and "branch=" in output["systemMessage"]
        assert "失败（请求超时）" in output["systemMessage"]
        if harness == "zcode":
            context = output["hookSpecificOutput"]["additionalContext"]
            assert output["systemMessage"] not in context
            assert "请在本次回复最前面原样显示" not in context
    finally:
        store.close()


def test_zcode_startup_still_injects_recalled_memories(runtime, monkeypatch):
    core, hooks = runtime
    core.configure_harness("zcode")
    monkeypatch.setattr(hooks.local_backend, "request", lambda *a, **k: ({"default_visible": 1, "account_total": 1}, 0, 0))
    monkeypatch.setattr(hooks, "search_memories", lambda *a, **k: core.MemorySearchResult(
        True, 1, 0, [{"id": "m1", "memory": "A remembered preference."}]
    ))
    store = core.EvidenceStore()
    try:
        output = hooks.local_session_output(store, {"session_id": "s", "cwd": os.getcwd()})
        context = output["hookSpecificOutput"]["additionalContext"]
        assert "A remembered preference." in context
        assert "请在本次回复最前面原样显示" not in context
        assert output["systemMessage"] not in context
    finally:
        store.close()
