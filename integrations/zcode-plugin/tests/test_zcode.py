from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
CORE_ROOT = HOST.parent / "agent-plugin-core"
sys.path.insert(0, str(CORE_ROOT))

from build.build import build  # noqa: E402


def test_zcode_uses_a_self_contained_official_core_and_only_real_native_events(tmp_path):
    root = build("zcode", "native", tmp_path / "bundle")
    manifest = json.loads((root / ".zcode-plugin/plugin.json").read_text())
    assert "hooks" not in manifest  # ZCode discovers hooks/hooks.json automatically.
    server = manifest["mcpServers"]["mem0"]
    assert server["command"] == "python3"
    assert server["args"] == ["${ZCODE_PLUGIN_ROOT}/core/mcp_server.py"]
    hooks = json.loads((root / "hooks/hooks.json").read_text())["hooks"]
    commands = [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]
    assert all("${ZCODE_PLUGIN_ROOT}/adapters/zcode/hook.py" in command for command in commands)
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop"}
    assert not (root / "agents").exists()
    assert not (root / "adapters/zcode/transcript.py").exists()
    # ZCode expands user_config only for MCP; its hooks do not receive those
    # options. Shared connection/settings keep MCP and automatic hooks aligned.
    assert "userConfig" not in manifest
    assert "user_config." not in json.dumps(manifest)
    assert (root / "core/memory_core.py").read_bytes() == (CORE_ROOT / "python/memory_core.py").read_bytes()
    assert not any("integrations/mem0-plugin" in p.read_text() for p in root.rglob("*.py"))


def _environment():
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_"))}
    return {**environment, "MEM0_MODE": "platform", "MEM0_TELEMETRY": "false", "MEM0_CODE_AUTO_FLUSH": "false"}


def test_real_zcode_native_payload_preserves_prompts_and_final_responses(tmp_path):
    root = build("zcode", "native", tmp_path / "bundle")
    transcript = tmp_path / "conversation.jsonl"
    for action, text in (("user-prompt", "Keep the schema compatible."),
                         ("stop", "Schema compatibility is preserved."),
                         ("user-prompt", "Keep the shared endpoint stable."),
                         ("stop", "The shared endpoint is unchanged.")):
        # createCompatibleHookStdin in the actual ZCode bundle writes one
        # message with no Claude UUID/session branch fields to a temp file.
        transcript.write_text(json.dumps({"message": {"role": "assistant" if action == "stop" else "user",
                                                      "content": [{"type": "text", "text": text}]}}) + "\n")
        payload = {"sessionId": "z-session", "session_id": "z-session", "cwd": str(tmp_path),
                   "hook_event_name": "Stop" if action == "stop" else "UserPromptSubmit",
                   "transcript_path": str(transcript)}
        payload.update({"last_assistant_message": text, "stop_hook_active": False} if action == "stop"
                       else {"prompt": text})
        result = subprocess.run([sys.executable, str(root / "adapters/zcode/hook.py"), action,
                                 "--plugin-data-dir", str(tmp_path / "data")], input=json.dumps(payload),
                                capture_output=True, text=True, env=_environment())
        assert result.returncode == 0, result.stderr
    with sqlite3.connect(tmp_path / "data/evidence.sqlite3") as connection:
        events = connection.execute("SELECT kind,payload_json FROM events ORDER BY id").fetchall()
    assert [event[0] for event in events] == ["user_prompt", "assistant_stop", "user_prompt", "assistant_stop"]
    assert "Schema compatibility is preserved." in events[1][1]
    assert "The shared endpoint is unchanged." in events[3][1]


def test_zcode_stop_durably_hands_off_each_turn_without_a_session_end_event(tmp_path):
    root = build("zcode", "native", tmp_path / "bundle")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"mode": "self-hosted", "auto_search": False}))
    code = """
import importlib.util,json,sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path.insert(0,str(root/'core'))
spec=importlib.util.spec_from_file_location('zcode_hook',root/'adapters/zcode/hook.py')
adapter=importlib.util.module_from_spec(spec);spec.loader.exec_module(adapter)
from memory_core import EvidenceStore,record_user_prompt
calls=[]
adapter.hook_runner.hand_off_flush=lambda payload,reason,**kw: calls.append([payload,reason,kw])
payload={'cwd':sys.argv[2],'session_id':'zcode-real-session','last_assistant_message':'A durable conclusion.'}
store=EvidenceStore()
record_user_prompt(store,{**payload,'prompt':'Remember this accepted project constraint.'})
adapter._stop(store,payload)
store.close()
print(json.dumps(calls))
"""
    environment = {**_environment(), "MEM0_MODE": "self-hosted", "MEM0_CODE_AUTO_FLUSH": "true",
                   "MEM0_SETTINGS_FILE": str(settings), "MEM0_CODE_DATA_DIR": str(tmp_path / "data")}
    result = subprocess.run([sys.executable, "-c", code, str(root), str(tmp_path)], env=environment,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    calls = json.loads(result.stdout)
    assert calls == [[{"cwd": str(tmp_path), "session_id": "zcode-real-session"}, "session-end", {}]]
    with sqlite3.connect(tmp_path / "data/evidence.sqlite3") as connection:
        packets = connection.execute("SELECT reason FROM flushes").fetchall()
    assert packets == [("session-end",)]
