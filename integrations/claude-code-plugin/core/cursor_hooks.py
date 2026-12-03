#!/usr/bin/env python3
"""Translate Cursor's native hooks into the shared Mem0 runtime."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
BUNDLED_CORE = HERE.parent.parent / "core"
CORE = BUNDLED_CORE if BUNDLED_CORE.is_dir() else HERE.parents[2] / "core" / "python"
sys.path.insert(0, str(CORE))

import hook_runner  # noqa: E402
import telemetry  # noqa: E402
from memory_core import (  # noqa: E402
    EvidenceStore,
    configure_harness,
    record_tool,
)

EVENTS = {
    "sessionStart": "session-start",
    "beforeSubmitPrompt": "user-prompt",
    "postToolUse": "post-tool",
    "postToolUseFailure": "post-tool-failure",
    "afterAgentResponse": "assistant-stop",
    "stop": "stop",
    "sessionEnd": "session-end",
    "preCompact": "pre-compact",
}


def normalize(payload: dict, event: str) -> dict:
    value = dict(payload)
    value["session_id"] = value.get("session_id") or value.get("conversation_id") or value.get("parent_conversation_id", "")
    roots = value.get("workspace_roots") or []
    if roots:
        value.setdefault("cwd", roots[0])
    if "tool_output" in value:
        value.setdefault("tool_response", value["tool_output"])
    if "error_message" in value:
        value.setdefault("tool_response", value["error_message"])
    if "text" in value:
        value.setdefault("last_assistant_message", value["text"])
    if "summary" in value:
        value.setdefault("last_assistant_message", value["summary"])
    return {"action": EVENTS[event], "payload": value}


def _record_failure(store, payload):
    return record_tool(store, payload, failed=True)


def _record_response(store, payload):
    hook_runner.default_record_stop(store, payload)


def _checkpoint_stop(store, payload):
    repo, session_id = hook_runner.default_record_stop(store, payload)
    if not hook_runner.automatic_flush_enabled():
        return
    if not hook_runner.local_backend.enabled() and not hook_runner.api_key():
        return
    context = {"cwd": repo.cwd, "session_id": session_id}
    if store.has_inflight_flush(repo.identity, session_id):
        if store.has_unflushed_events(repo.identity, session_id):
            hook_runner.hand_off_flush(context, "stop", wait_for_inflight=True)
    elif store.prepare_flush(repo, session_id, "stop") is not None:
        # The editor's shell executor may already be gone at window_close.
        # Persist the completed turn while the agent loop is still running.
        hook_runner.hand_off_flush(context, "stop")


def run_event(event: str, raw: dict, *, claude_import: bool = False) -> int:
    if event not in EVENTS:
        return 2
    normalized = normalize(raw, event)
    if not normalized["payload"].get("session_id"):
        return 0
    if claude_import:
        # Cursor does not provide Claude's plugin-data variable. Keep its queue
        # separate even when the imported command contains that literal token.
        os.environ["MEM0_CODE_DATA_DIR"] = os.environ.get("MEM0_CURSOR_DATA_DIR") or str(
            Path.home() / ".mem0" / "cursor-plugin"
        )
    action = normalized["action"]
    arguments = {
        "session-end": ["flush", "--reason", "session-end"],
        "pre-compact": ["flush", "--reason", "pre-compact"],
        "stop": ["cursor-stop"],
    }.get(action, [action])
    sys.argv = [sys.argv[0], *arguments]
    sys.stdin = io.StringIO(json.dumps(normalized["payload"]))

    configure_harness("cursor", data_dir_name="cursor-plugin", source_tag="cursor_plugin")
    telemetry.init(harness="cursor", source_tag="CURSOR_PLUGIN")
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        result = hook_runner.run(
            extra_actions={
                "post-tool-failure": _record_failure,
                "assistant-stop": _record_response,
                "cursor-stop": _checkpoint_stop,
            },
            automatic_flush_reasons={"session-end", "pre-compact"},
        )
    context = []
    for line in captured.getvalue().splitlines():
        try:
            output = json.loads(line)
            text = output.get("hookSpecificOutput", {}).get("additionalContext", "")
            if text:
                context.append(text)
        except (ValueError, AttributeError):
            continue
    # Cursor only accepts additional_context on sessionStart and postToolUse.
    # Cache prompt recall until the next supported tool boundary.
    store = EvidenceStore()
    try:
        cache_key = "cursor-recall:" + normalized["payload"]["session_id"]
        if event == "beforeSubmitPrompt" and context:
            store.set_setting(cache_key, "\n".join(context))
        if event in {"postToolUse", "postToolUseFailure"}:
            cached = store.setting(cache_key, "")
            if cached:
                context.insert(0, cached)
                store.set_setting(cache_key, "")
    finally:
        store.close()
    native_output = {}
    if context and event in {"sessionStart", "postToolUse", "postToolUseFailure"}:
        native_output["additional_context"] = "\n".join(context)
    if event == "sessionStart":
        environment = {
            key: value
            for key in (
                "PLUGIN_OPTION_API_KEY",
                "PLUGIN_OPTION_USER_ID",
                "PLUGIN_OPTION_TOP_K",
                "PLUGIN_OPTION_MAX_CONTEXT_CHARS",
                "PLUGIN_OPTION_SEARCH_SCOPE",
            )
            if (value := os.environ.get(key))
        }
        if environment:
            native_output["env"] = environment
    if native_output:
        print(json.dumps(native_output))
    return result


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in EVENTS:
        return 2
    event = sys.argv[1]
    try:
        raw = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        raw = {}
    return run_event(event, raw if isinstance(raw, dict) else {})


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        hook_runner.log_failure(exc)
        raise SystemExit(0) from None
