#!/usr/bin/env python3
"""Detached remote checkpoint worker.

Claude Code may cancel SessionEnd hooks as a print-mode process exits. The hook
therefore persists its input first and launches this process in a new session.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import local_backend
import native_memory
import telemetry
from local_delivery import delivery_lock, retry_delay
from memory_core import (
    EvidenceStore,
    checkpoint_session,
    configure_harness,
    data_dir,
    touch_handoff_heartbeat,
)


def _packet_retry_at(store: EvidenceStore, session_id: str) -> float:
    """Every handoff of a session resends the same failed packet, so they share its backoff."""
    failed = store.failed_packet(session_id)
    return failed[1] + retry_delay(failed[0]) if failed else 0.0


def drain_local(initial: Path) -> int:
    """Keep synchronous OSS extraction serialized and failed input on disk."""
    pending = initial.parent
    with delivery_lock(data_dir()) as acquired:
        if not acquired:
            if initial.exists():
                initial.replace(initial.with_suffix(".json"))
            return 0
        # The lock proves no compatible worker owns a .running file now.
        for path in pending.glob("*.running"):
            path.replace(path.with_suffix(".json"))
        while True:
            if local_backend.settings().get("auto_save") is False:
                return 0
            paths = sorted(pending.glob("*.json"), key=lambda p: p.stat().st_mtime)
            if not paths:
                return 0
            soonest = time.time() + 30
            progressed = False
            for path in paths:
                payload = {}
                retry_at = 0.0
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    due = float(payload.get("next_attempt_at", 0))
                    if "delay_seconds" in payload:
                        due = time.time() + float(payload.pop("delay_seconds"))
                        payload["next_attempt_at"] = due
                    if due > time.time():
                        soonest = min(soonest, due)
                        path.write_text(json.dumps(payload), encoding="utf-8")
                        continue
                    os.environ["MEM0_CODE_HANDOFF_PATH"] = str(path)
                    store = EvidenceStore()
                    try:
                        if store.is_paused():
                            return 0
                        hook_input = payload.get("hook_input") or {}
                        reason = str(payload.get("reason") or "checkpoint")
                        if reason == "native-memory":
                            progressed = True
                            result = native_memory.sync_job(store, hook_input)
                        else:
                            session_id = str(hook_input.get("session_id") or "unknown-session")
                            retry_at = _packet_retry_at(store, session_id)
                            if retry_at > time.time():
                                soonest = min(soonest, retry_at)
                                payload["next_attempt_at"] = retry_at
                                path.write_text(json.dumps(payload), encoding="utf-8")
                                continue
                            progressed = True
                            result = checkpoint_session(store, hook_input, reason)
                            retry_at = _packet_retry_at(store, session_id)
                    finally:
                        store.close()
                    if result.get("status") in {"semantic-succeeded", "explicitly-stored", "nothing-to-flush",
                                                "native-memory-succeeded"}:
                        path.unlink(missing_ok=True)
                        print(json.dumps({"status": result["status"], "delivery": "durable-local"}), flush=True)
                        continue
                except Exception as exc:
                    result = {"status": "error", "error_type": type(exc).__name__}
                payload["attempts"] = int(payload.get("attempts", 0)) + 1
                if retry_at <= time.time():  # The packet itself was not attempted.
                    retry_at = time.time() + retry_delay(payload["attempts"])
                payload["next_attempt_at"] = retry_at
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(payload), encoding="utf-8")
                temporary.replace(path)
                print(json.dumps({"status": "retained-for-retry", "attempts": payload["attempts"]}), flush=True)
            if not progressed:
                time.sleep(max(0.1, min(30, soonest - time.time())))


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    handoff_path = Path(sys.argv[1])
    os.environ["MEM0_CODE_HANDOFF_PATH"] = str(handoff_path)
    harness = os.environ.get("MEM0_PLUGIN_HARNESS")
    if harness:
        source_tag = os.environ.get("MEM0_PLUGIN_SOURCE_TAG", "")
        configure_harness(
            harness,
            env_prefix=os.environ.get("MEM0_PLUGIN_ENV_PREFIX", ""),
            data_dir_name=os.environ.get("MEM0_PLUGIN_DATA_DIR_NAME", ""),
            source_tag=source_tag,
        )
        telemetry.init(harness=harness, source_tag=source_tag.upper())
    if local_backend.enabled():
        return drain_local(handoff_path)
    completed = False
    try:
        payload = json.loads(handoff_path.read_text(encoding="utf-8"))
        delay = float(payload.get("delay_seconds") or 0)
        if delay > 0:
            payload.pop("delay_seconds", None)
            temporary = handoff_path.with_suffix(f".{os.getpid()}.tmp")
            try:
                temporary.write_text(json.dumps(payload), encoding="utf-8")
                temporary.replace(handoff_path)
            finally:
                temporary.unlink(missing_ok=True)
            time.sleep(delay)
            if not handoff_path.exists():
                return 0
        hook_input = payload.get("hook_input") or {}
        reason = str(payload.get("reason") or "checkpoint")
        wait_for_inflight = bool(payload.get("wait_for_inflight"))
        store = EvidenceStore()
        try:
            if wait_for_inflight:
                session_id = str(
                    hook_input.get("session_id") or "unknown-session"
                )
                repo = store.repo_for_session(session_id, hook_input.get("cwd"))
                deadline = time.monotonic() + float(
                    os.environ.get("MEM0_CODE_EXTRACTION_WAIT_SECONDS", "120")
                )
                while (
                    store.has_inflight_flush(repo.identity, session_id)
                    and time.monotonic() < deadline
                ):
                    touch_handoff_heartbeat()
                    time.sleep(0.25)
                if store.has_inflight_flush(repo.identity, session_id):
                    # A synchronous local extraction may outlive this wait.
                    # Keep the handoff recoverable instead of concurrently
                    # submitting the active packet's unfinished batch.
                    print(json.dumps({"status": "waiting-for-inflight"}), flush=True)
                    return 0
            # Hooks capture the conversation before handoff; the worker only flushes it.
            result = (native_memory.sync_job(store, hook_input) if reason == "native-memory"
                      else checkpoint_session(store, hook_input, reason))
            print(json.dumps(result, sort_keys=True), flush=True)
            completed = result.get("status") in {
                "semantic-succeeded",
                "explicitly-stored",
                "nothing-to-flush",
                "native-memory-succeeded",
            }
        finally:
            store.close()
        return 0
    finally:
        telemetry.flush()
        if completed:
            try:
                handoff_path.unlink()
            except OSError:
                pass
        elif handoff_path.suffix == ".running":
            try:
                handoff_path.replace(handoff_path.with_suffix(".json"))
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
