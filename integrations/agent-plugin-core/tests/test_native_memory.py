"""Optional local Markdown mirrors use the official durable handoff worker."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

CORE = Path(__file__).resolve().parents[1] / "python"


@pytest.fixture()
def mirror(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.syspath_prepend(str(CORE))
    rows = []
    calls = []
    state = {"enabled": True, "settings": {}, "fail_chunk": 0}

    def context(project, session_id=None, scope="auto"):
        return {"user_id": "test-user", "source_client": "claude-code", "project_id": project,
                "session_id": session_id, "scope": scope}

    def request(method, path, payload=None, *, query=None, timeout=15):
        calls.append((method, path, payload, query))
        if path == "/stats":
            return {"default_visible": 100, "account_total": 102}, 0, 0
        if method == "GET":
            return {"results": [row.copy() for row in rows if row["app_id"] == query["project_id"]]}, 0, 0
        if method == "POST":
            index = payload["metadata"]["chunk_index"]
            if state["fail_chunk"] == index:
                raise OSError("temporarily unavailable")
            row = {"id": f"new-{len(calls)}", "app_id": payload["project_id"],
                   "metadata": payload["metadata"].copy(), "memory": payload["messages"][0]["content"]}
            rows.append(row)
            return {"results": [{"id": row["id"], "event": "ADD"}]}, 0, 0
        assert method == "DELETE"
        memory_id = path.rsplit("/", 1)[-1]
        rows[:] = [row for row in rows if row["id"] != memory_id]
        return {"message": "deleted"}, 0, 0

    backend = SimpleNamespace(enabled=lambda: state["enabled"], settings=lambda: state["settings"],
                              user_id=lambda: "test-user", context=context, request=request)
    monkeypatch.setitem(sys.modules, "local_backend", backend)
    spec = importlib.util.spec_from_file_location("native_memory_under_test", CORE / "native_memory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    store = SimpleNamespace(repo_for_session=lambda session, cwd: SimpleNamespace(app_id=cwd, branch="test"))
    return SimpleNamespace(module=module, rows=rows, calls=calls, state=state, store=store, home=tmp_path)


def _file(mirror, client="claude", text="Use explicit dependency versions."):
    parent = (mirror.home / ".claude/projects/test/memory" if client == "claude"
              else mirror.home / ".zcode/cli/memories/projects/test/memory")
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / "MEMORY.md"
    path.write_text(text)
    return path


def _payload(path, cwd="project-a", response=None):
    return {"cwd": cwd, "session_id": "session-a", "tool_name": "Write",
            "tool_input": {"file_path": str(path)}, "tool_response": response or {"success": True}}


def test_only_successful_native_markdown_writes_create_minimal_jobs(mirror):
    path = _file(mirror)
    payload = _payload(path)
    payload["tool_input"]["content"] = "DO_NOT_PERSIST_TOOL_PAYLOAD"
    job = mirror.module.prepare_job(payload, "claude")
    assert job == {"cwd": "project-a", "session_id": "session-a",
                   "native_memory_file": str(path), "native_memory_client": "claude"}
    for failure in ({"isError": True}, {"is_error": True}, {"success": False}, {"exit_code": 1}):
        assert mirror.module.prepare_job(_payload(path, response=failure), "claude") is None
    assert mirror.module.prepare_job({**payload, "tool_name": "Read"}, "claude") is None
    assert mirror.module.prepare_job(payload, "zcode") is None
    path.with_suffix(".txt").write_text("text")
    assert mirror.module.prepare_job(_payload(path.with_suffix(".txt")), "claude") is None


def test_native_paths_cannot_escape_the_current_home(mirror):
    outside = mirror.home.parent / "outside-native/.claude/projects/test/memory/MEMORY.md"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_text("external")
    assert mirror.module.prepare_job(_payload(outside), "claude") is None
    path = _file(mirror)
    path.unlink()
    path.symlink_to(outside)
    assert mirror.module.prepare_job(_payload(path), "claude") is None


def test_local_mode_and_native_sync_switch_are_respected(mirror):
    path = _file(mirror)
    mirror.state["enabled"] = False
    assert mirror.module.prepare_job(_payload(path), "claude") is None
    mirror.state["enabled"] = True
    mirror.state["settings"] = {"native_memory_sync": False}
    assert mirror.module.prepare_job(_payload(path), "claude") is None


def test_same_native_file_in_different_projects_is_preserved_and_repeats_are_idempotent(mirror):
    path = _file(mirror)
    for project in ("project-a", "project-b", "project-a"):
        job = mirror.module.prepare_job(_payload(path, cwd=project), "claude")
        assert mirror.module.sync_job(mirror.store, job)["status"] == "native-memory-succeeded"
    assert len(mirror.rows) == 2
    assert {row["app_id"] for row in mirror.rows} == {"project-a", "project-b"}
    assert len([call for call in mirror.calls if call[0] == "POST"]) == 2


def test_zcode_and_claude_same_filename_have_separate_sources(mirror):
    for client in ("claude", "zcode"):
        job = mirror.module.prepare_job(_payload(_file(mirror, client)), client)
        mirror.module.sync_job(mirror.store, job)
    assert {row["metadata"]["source"] for row in mirror.rows} == {"claude-native-memory", "zcode-native-memory"}


def test_replacement_never_deletes_old_mirror_before_every_chunk_is_stored(mirror):
    path = _file(mirror)
    old = {"id": "old", "app_id": "project-a",
           "metadata": {"source": "claude-native-memory", "file": "memory/MEMORY.md", "content_hash": "old"}}
    other = {"id": "other", "app_id": "project-a",
             "metadata": {"source": "zcode-native-memory", "file": "memory/MEMORY.md"}}
    mirror.rows.extend([old, other])
    path.write_text("replacement fact " * 1000)
    job = mirror.module.prepare_job(_payload(path), "claude")
    mirror.state["fail_chunk"] = 2
    with pytest.raises(OSError):
        mirror.module.sync_job(mirror.store, job)
    assert any(row["id"] == "old" for row in mirror.rows)
    assert not any(call[0] == "DELETE" for call in mirror.calls)
    mirror.state["fail_chunk"] = 0
    assert mirror.module.sync_job(mirror.store, job)["status"] == "native-memory-succeeded"
    assert not any(row["id"] == "old" for row in mirror.rows)
    assert any(row["id"] == "other" for row in mirror.rows)
    chunks = [row["metadata"] for row in mirror.rows if row["id"] != "other"]
    assert {row["chunk_index"] for row in chunks} == set(range(1, chunks[0]["chunk_count"] + 1))
    assert len(chunks) == chunks[0]["chunk_count"]


def test_native_failure_keeps_the_official_pending_handoff_for_retry(mirror, monkeypatch):
    import json

    monkeypatch.setenv("MEM0_PLUGIN_HARNESS", "")
    monkeypatch.setenv("MEM0_TELEMETRY", "false")
    spec = importlib.util.spec_from_file_location("native_worker_under_test", CORE / "flush_worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    pending = mirror.home / "job.running"
    pending.write_text(json.dumps({"reason": "native-memory", "hook_input": {"session_id": "test"}}))
    monkeypatch.setattr(sys, "argv", ["flush_worker.py", str(pending)])
    monkeypatch.setattr(worker, "EvidenceStore", lambda: SimpleNamespace(close=lambda: None, is_paused=lambda: False))

    def failed(*args):
        raise OSError("temporary error")

    monkeypatch.setattr(worker.native_memory, "sync_job", failed)
    # Interrupt the detached worker between retries, like a host/process exit.
    monkeypatch.setattr(worker.time, "sleep", lambda _: (_ for _ in ()).throw(OSError("worker exit")))
    with pytest.raises(OSError):
        worker.main()
    assert pending.with_suffix(".json").exists()
    retained = json.loads(pending.with_suffix(".json").read_text())
    assert retained["attempts"] == 1
    retained["next_attempt_at"] = 0
    pending.with_suffix(".json").write_text(json.dumps(retained))
    pending.with_suffix(".json").replace(pending)
    monkeypatch.setattr(worker.native_memory, "sync_job", lambda *args: {"status": "native-memory-succeeded"})
    assert worker.main() == 0
    assert not pending.exists()


def test_local_session_banner_distinguishes_global_read_scope_and_current_project(mirror, monkeypatch):
    spec = importlib.util.spec_from_file_location("local_hook_under_test", CORE / "hook_runner.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    monkeypatch.setattr(hook, "search_scope", lambda: "global")
    monkeypatch.setattr(hook, "search_memories", lambda *a, **kw: SimpleNamespace(
        succeeded=True, matched_count=0, already_shown_count=0, memories=[]
    ))
    context = hook.local_session_output(mirror.store, {"session_id": "s", "cwd": "project-a"})
    message = context["hookSpecificOutput"]["additionalContext"]
    assert "scope=global | project=project-a" in message
    assert "100 globally visible / 102 account (includes expired)" in message
    assert "persistent background queue" in message
    mirror.state["enabled"] = False
    assert hook.local_session_output(mirror.store, {}) == {}


def test_native_io_renews_the_official_worker_lease_before_and_after_requests(mirror, monkeypatch):
    import os
    import time

    handoff = mirror.home / "mirror.running"
    handoff.write_text("{}")
    stale = time.time() - 400
    os.utime(handoff, (stale, stale))
    monkeypatch.setenv("MEM0_CODE_HANDOFF_PATH", str(handoff))
    original = mirror.module.local_backend.request
    observed = []

    def request(*args, **kwargs):
        assert time.time() - handoff.stat().st_mtime < 2
        observed.append(args[0])
        result = original(*args, **kwargs)
        os.utime(handoff, (stale, stale))
        return result

    monkeypatch.setattr(mirror.module.local_backend, "request", request)
    mirror.rows.append({"id": "old", "app_id": "project-a", "metadata": {
        "source": "claude-native-memory", "file": "memory/MEMORY.md", "content_hash": "old"}})
    job = mirror.module.prepare_job(_payload(_file(mirror)), "claude")
    mirror.module.sync_job(mirror.store, job)
    assert observed == ["GET", "POST", "GET", "DELETE"]
    assert time.time() - handoff.stat().st_mtime < 2


def test_keyless_local_automatic_checkpoints_still_queue_but_disabled_auto_save_does_not(mirror, monkeypatch):
    import json

    spec = importlib.util.spec_from_file_location("checkpoint_hook_under_test", CORE / "hook_runner.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    monkeypatch.setattr(hook, "api_key", lambda: "")
    monkeypatch.setenv("MEM0_CODE_AUTO_FLUSH", "true")
    monkeypatch.setenv("MEM0_CODE_IDLE_FLUSH_SECONDS", "0")
    calls = []
    monkeypatch.setattr(hook, "hand_off_flush", lambda payload, reason: calls.append(reason))
    store = SimpleNamespace(checkpoint_due=lambda *args: True, prepare_flush=lambda *args: ("id", []),
                            has_inflight_flush=lambda *args: False, has_unflushed_events=lambda *args: True)
    repo = SimpleNamespace(identity="test-project")
    assert hook.schedule_periodic_checkpoint(store, {}, repo, "session") is True
    assert calls == ["periodic"]
    monkeypatch.setenv("MEM0_CODE_IDLE_FLUSH_SECONDS", "1")
    monkeypatch.setattr(hook, "_launch_handoff", lambda path:
                        calls.append(json.loads(path.read_text())["reason"]) or True)
    assert hook.schedule_idle_flush(store, {}, repo, "session") is True
    assert calls == ["periodic", "idle"]
    mirror.state["settings"]["auto_save"] = False
    assert hook.schedule_periodic_checkpoint(store, {}, repo, "session") is False
    assert hook.schedule_idle_flush(store, {}, repo, "session") is False


def test_native_io_renews_an_active_file_lock_across_the_stale_threshold(mirror, monkeypatch):
    import os
    import time

    original = mirror.module.local_backend.request
    source, filename = "claude-native-memory", "memory/MEMORY.md"
    with mirror.module._file_lock("project-a", source, filename) as lease:
        path = next((mirror.home / "data/native-memory-locks").glob("*.lock"))
        stale = time.time() - 901
        os.utime(path, (stale, stale))

        def request(*args, **kwargs):
            assert time.time() - path.stat().st_mtime < 2
            with pytest.raises(OSError, match="active"):
                with mirror.module._file_lock("project-a", source, filename):
                    pytest.fail("An active replacement lock was stolen")
            result = original(*args, **kwargs)
            os.utime(path, (stale, stale))
            return result

        monkeypatch.setattr(mirror.module.local_backend, "request", request)
        mirror.module._request("GET", "/memories", query={"project_id": "project-a"}, _lease=lease)
        assert time.time() - path.stat().st_mtime < 2
    assert not path.exists()


def test_releasing_a_replaced_native_lock_never_deletes_the_new_owner(mirror):
    with mirror.module._file_lock("project-a", "claude-native-memory", "memory/MEMORY.md"):
        path = next((mirror.home / "data/native-memory-locks").glob("*.lock"))
        path.unlink()
        path.write_text("a-new-owner-token")
    assert path.read_text() == "a-new-owner-token"


def test_an_abandoned_legacy_native_lock_is_still_recovered(mirror):
    import os
    import time

    with mirror.module._file_lock("project-a", "claude-native-memory", "memory/MEMORY.md"):
        path = next((mirror.home / "data/native-memory-locks").glob("*.lock"))
    path.write_text("")
    stale = time.time() - 901
    os.utime(path, (stale, stale))
    with mirror.module._file_lock("project-a", "claude-native-memory", "memory/MEMORY.md"):
        assert path.exists()
    assert not path.exists()


@pytest.mark.parametrize("still_active", [True, False])
def test_waiting_worker_never_takes_over_an_active_packet_after_its_wait_deadline(
    mirror, monkeypatch, still_active,
):
    import json

    monkeypatch.setenv("MEM0_PLUGIN_HARNESS", "")
    monkeypatch.setenv("MEM0_TELEMETRY", "false")
    monkeypatch.setenv("MEM0_CODE_EXTRACTION_WAIT_SECONDS", "0")
    spec = importlib.util.spec_from_file_location("waiting_worker_under_test", CORE / "flush_worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    monkeypatch.setattr(worker.local_backend, "enabled", lambda: False)
    pending = mirror.home / "waiting.running"
    pending.write_text(json.dumps({"reason": "session-end", "wait_for_inflight": True,
                                  "hook_input": {"session_id": "test", "cwd": "project-a"}}))
    monkeypatch.setattr(sys, "argv", ["flush_worker.py", str(pending)])
    store = SimpleNamespace(close=lambda: None, repo_for_session=lambda *args: SimpleNamespace(identity="repo"),
                            has_inflight_flush=lambda *args: still_active)
    monkeypatch.setattr(worker, "EvidenceStore", lambda: store)
    flushed = []
    monkeypatch.setattr(worker, "checkpoint_session", lambda *args:
                        flushed.append("checkpoint") or {"status": "semantic-succeeded"})
    assert worker.main() == 0
    assert flushed == ([] if still_active else ["checkpoint"])
    assert not pending.exists()
    assert pending.with_suffix(".json").exists() is still_active
