#!/usr/bin/env python3
"""Claude Code hooks for Mem0."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_here = Path(__file__).resolve()
_bundled_core = _here.parents[2] / "core"
_core_dir = _bundled_core if (_bundled_core / "memory_core.py").is_file() else _bundled_core / "python"
sys.path.insert(0, str(_core_dir))
sys.path.insert(0, str(_here.parent))

import hook_runner  # noqa: E402
import native_memory  # noqa: E402
import telemetry  # noqa: E402
from memory_core import (  # noqa: E402
    configure_harness,
    record_subagent_start,
    record_subagent_stop,
    record_tool,
)
from transcript import record_stop  # noqa: E402

configure_harness("claude-code", data_dir_name="claude-code-plugin", source_tag="claude_code_plugin")
telemetry.init(harness="claude-code", source_tag="CLAUDE_CODE_PLUGIN")


def _sidekick_start(store, hook_input):
    context = record_subagent_start(store, {"agent_type": "mem0:sidekick", **hook_input})
    if context:
        return {
            "hookSpecificOutput": {
                "hookEventName": "SubagentStart",
                "additionalContext": context,
            },
        }


def _sidekick_stop(store, hook_input):
    record_subagent_stop(store, {"agent_type": "mem0:sidekick", **hook_input})


def _post_tool(store, hook_input):
    record_tool(store, hook_input)
    job = native_memory.prepare_job(hook_input, "claude")
    if job:
        hook_runner.hand_off_flush(job, "native-memory")


if __name__ == "__main__":
    payload = hook_runner.read_hook_input()
    if payload.get("cursor_version"):
        import cursor_hooks

        try:
            event = payload.get("hook_event_name", "")
            if event not in cursor_hooks.EVENTS:
                raise SystemExit(0)
            raise SystemExit(cursor_hooks.run_event(event, payload, claude_import=True))
        except Exception as exc:
            hook_runner.log_failure(exc)
            raise SystemExit(0) from None
    sys.stdin = io.StringIO(json.dumps(payload))
    if len(sys.argv) > 1 and sys.argv[1] == "post-tool":
        sys.argv[1] = "claude-post-tool"
    hook_runner.entry_point(
        record_stop_fn=record_stop,
        extra_actions={
            "claude-post-tool": _post_tool,
            "post-tool-failure": lambda s, h: record_tool(s, h, failed=True),
            "sidekick-start": _sidekick_start,
            "sidekick-stop": _sidekick_stop,
        },
        data_dir_env="MEM0_CODE_DATA_DIR",
        automatic_flush_reasons={"session-end", "pre-compact"},
    )
