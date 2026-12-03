#!/usr/bin/env python3
"""ZCode's Claude-compatible hooks, using the upstream Mem0 runtime."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2] / "core"))
sys.path.insert(0, str(HERE.parent))

import hook_runner  # noqa: E402
import local_backend  # noqa: E402
import native_memory  # noqa: E402
import telemetry  # noqa: E402
from memory_core import api_key, configure_harness, record_tool  # noqa: E402

configure_harness("zcode", data_dir_name="zcode-plugin", source_tag="zcode_plugin")
telemetry.init(harness="zcode", source_tag="ZCODE_PLUGIN")


def _post_tool(store, payload):
    record_tool(store, payload)
    job = native_memory.prepare_job(payload, "zcode")
    if job:
        hook_runner.hand_off_flush(job, "native-memory")


def _stop(store, payload):
    # ZCode sends the final response directly. Its transcript_path is a
    # temporary single-message file without Claude's UUID/branch structure.
    repo, session_id = hook_runner.default_record_stop(store, payload)
    if not hook_runner.automatic_flush_enabled() or (not local_backend.enabled() and not api_key()):
        return
    context = {"cwd": repo.cwd, "session_id": session_id}
    running = store.has_inflight_flush(repo.identity, session_id)
    if running:
        hook_runner.hand_off_flush(context, "session-end", wait_for_inflight=True)
    elif store.prepare_flush(repo, session_id, "session-end") is not None:
        # This runtime exposes Stop, but no SessionEnd or PreCompact hook.
        # Hand off at every completed turn instead of waiting for an event
        # the host cannot emit or an idle worker the process may outlive.
        hook_runner.hand_off_flush(context, "session-end")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "post-tool":
        sys.argv[1] = "zcode-post-tool"
    if len(sys.argv) > 1 and sys.argv[1] == "stop":
        sys.argv[1] = "zcode-stop"
    hook_runner.entry_point(
        extra_actions={"zcode-post-tool": _post_tool,
                       "zcode-stop": _stop,
                       "post-tool-failure": lambda store, payload: record_tool(store, payload, failed=True)},
        data_dir_env="MEM0_CODE_DATA_DIR",
    )
