"""Exercise Cursor's actual Claude-plugin import with native Cursor payloads."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

CORE_ROOT = Path(__file__).resolve().parents[2] / "agent-plugin-core"
sys.path.insert(0, str(CORE_ROOT))
from build.build import build  # noqa: E402


@pytest.fixture
def imported_plugin(tmp_path):
    plugin = build("claude-code", "native", tmp_path / "plugin")
    home = tmp_path / "home"
    connection = home / ".mem0" / "connection.json"
    connection.parent.mkdir(parents=True)
    connection.write_text(json.dumps({"mode": "self-hosted", "user_id": "test-owner"}))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_"))
        and k not in {"CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR", "PLUGIN_DATA"}
    }
    env.update(HOME=str(home), MEM0_TELEMETRY="false", MEM0_CODE_MIN_QUERY_CHARS="99999",
               MEM0_CODE_DATA_DIR=str(tmp_path / "claude-data"))
    data = home / ".mem0" / "cursor-plugin"

    def invoke(event, action, *, native=False, **extra):
        script = plugin / ("core/cursor_hooks.py" if native else "adapters/claude/hook.py")
        bootstrap = (
            "import sys,runpy; sys.path.insert(0,sys.argv[1]); "
            "import hook_runner,local_backend; "
            "hook_runner._launch_handoff=lambda path:False; "
            "local_backend.request=lambda *a,**kw:"
            "({'default_visible':0,'account_total':0,'results':[]},0,0); "
            "sys.argv=sys.argv[2:]; runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        payload = {"conversation_id": "cursor-session", "session_id": "cursor-session",
                   "cursor_version": "3.21.18", "hook_event_name": event,
                   "workspace_roots": [str(workspace)], **extra}
        arguments = [event] if native else [action, "--plugin-data-dir", "${CLAUDE_PLUGIN_DATA}"]
        result = subprocess.run(
            [sys.executable, "-c", bootstrap, str(plugin / "core"), str(script), *arguments],
            input=json.dumps(payload), env={**env, **({"MEM0_CODE_DATA_DIR": str(data)} if native else {})},
            cwd=plugin, text=True, capture_output=True, timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return result

    return invoke, data, home, env


def test_imported_cursor_turn_is_durable_before_window_close(imported_plugin):
    invoke, data, _, _ = imported_plugin
    invoke("sessionStart", "session-start")
    invoke("beforeSubmitPrompt", "user-prompt", prompt="Use the durable shared memory queue.")
    invoke("afterAgentResponse", "", native=True, text="The capture path uses the shared background worker.")
    invoke("stop", "stop", status="completed")

    assert (data / "evidence.sqlite3").is_file(), "Cursor must not use Claude's plugin-data directory"
    with sqlite3.connect(data / "evidence.sqlite3") as db:
        events = db.execute("SELECT app_id,kind FROM events WHERE session_id='cursor-session'").fetchall()
        assert {row[0] for row in events} == {"workspace"}
        assert [row[1] for row in events].count("user_prompt") == 1
        assert [row[1] for row in events].count("assistant_stop") == 1
        assert db.execute("SELECT status FROM flushes").fetchall() == [("prepared",)]
    jobs = list((data / "pending").glob("*.json"))
    assert len(jobs) == 1, "Stop must enqueue without waiting for sessionEnd or idle timeout"
    job = json.loads(jobs[0].read_text())
    assert job["hook_input"]["session_id"] == "cursor-session"
    assert job["reason"] == "stop"


def test_new_cursor_turn_waits_for_inflight_packet_without_losing_delta(imported_plugin):
    invoke, data, _, _ = imported_plugin
    invoke("beforeSubmitPrompt", "user-prompt", prompt="First completed turn.")
    invoke("stop", "stop", text="First answer.")
    invoke("beforeSubmitPrompt", "user-prompt", prompt="Second completed turn.")
    invoke("stop", "stop", text="Second answer.")

    jobs = [json.loads(p.read_text()) for p in (data / "pending").glob("*.json")]
    assert len(jobs) == 2
    assert sum(bool(job.get("wait_for_inflight")) for job in jobs) == 1


def test_cursor_automatic_save_can_still_be_disabled(imported_plugin):
    invoke, data, home, _ = imported_plugin
    (home / ".mem0/settings.json").write_text(json.dumps({"auto_save": False}))
    invoke("beforeSubmitPrompt", "user-prompt", prompt="Keep this local while capture is disabled.")
    invoke("stop", "stop", text="Local answer.")
    assert (data / "evidence.sqlite3").is_file()
    assert not list((data / "pending").glob("*.json"))


def test_imported_claude_only_agent_events_are_ignored_in_cursor(imported_plugin):
    invoke, data, _, _ = imported_plugin
    invoke("subagentStart", "sidekick-start", agent_id="not-a-cursor-memory-agent")
    assert not data.exists()
