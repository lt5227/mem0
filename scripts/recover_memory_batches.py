"""Recover local failed captures with official extraction and append-only promotion.

Extraction runs under a disposable user. Only its extracted facts are appended to
the real user with infer=False, so replay cannot update/delete pre-existing facts.
Private backups, original captures and per-fact delivery receipts are retained.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from probe_installed_scope_clients import API

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "integrations/agent-plugin-core/python"))
import memory_core as core  # noqa: E402
from local_delivery import delivery_lock  # noqa: E402


def roots(home):
    return {
        "codex": home / ".codex/plugins/data/mem0-mem0-plugins",
        "claude-code": home / ".claude/plugins/data/mem0-mem0-plugins",
        "cursor": home / ".mem0/cursor-plugin",
        "zcode": home / ".zcode/cli/plugins/data/mem0@mem0-plugins",
    }


def inventory(api, user, client="codex"):
    result = api.request(
        "GET",
        "/memories",
        query={"user_id": user, "source_client": client, "scope": "global", "top_k": 10000, "show_expired": "true"},
    )
    rows = result["results"]
    if len(rows) >= 10000:
        raise RuntimeError("Complete recovery inventory exceeds the safe page window")
    if any(row.get("user_id") != user for row in rows):
        raise RuntimeError("Recovery inventory escaped its authoritative user")
    return rows


def packets(directory):
    with sqlite3.connect(directory / "evidence.sqlite3", timeout=30) as db:
        db.row_factory = sqlite3.Row
        records = db.execute("""SELECT * FROM flushes WHERE status NOT IN
            ('semantic-succeeded','explicitly-stored') ORDER BY created_at""").fetchall()
        for row in records:
            row = dict(row)
            # Current work still being delivered is not a historical recovery.
            if time.time() - datetime.fromisoformat(row["updated_at"]).timestamp() < 180:
                continue
            events = db.execute("SELECT * FROM events WHERE flush_id=? ORDER BY id", (row["packet_id"],)).fetchall()
            scope = db.execute("SELECT * FROM session_scopes WHERE session_id=?", (row["session_id"],)).fetchone()
            cwd = scope["root"] if scope else str(ROOT)
            repo = core.RepoContext(cwd, cwd, row["repo_id"], row["app_id"], "unknown", "", row["app_id"])
            values = [
                {
                    "id": event["id"],
                    "created_at": event["created_at"],
                    "kind": event["kind"],
                    "payload": json.loads(event["payload_json"]),
                }
                for event in events
            ]
            structured = core.build_episode(repo, row["session_id"], row["packet_id"], values)[1]
            batches = core.extraction_message_batches(core.build_extraction_messages(structured))
            yield row, [batch for batch in batches if batch], cwd


def save_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)


def recover(api, user, client, directory, ledger_path, *, apply=False):
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {"packets": {}}
    report = {"client": client, "candidates": 0, "completed": 0, "empty": 0, "new_facts": 0, "failed": 0}
    known = {row.get("metadata", {}).get("recovery_key"): row["id"] for row in inventory(api, user)} if apply else {}
    for packet, batches, cwd in packets(directory):
        report["candidates"] += 1
        packet_id = packet["packet_id"]
        if not apply:
            report["empty"] += not bool(batches)
            continue
        receipts = core._stored_event_ids(packet.get("semantic_event_id"))
        acknowledgments = receipts[: len(batches)] + [""] * max(0, len(batches) - len(receipts))
        try:
            for index, messages in enumerate(batches):
                if acknowledgments[index].startswith(f"local:{packet_id}:{index}:"):
                    continue
                key = f"{client}:{packet_id}:{index}"
                state = ledger["packets"].setdefault(key, {"facts": [], "committed": {}})
                stage_user = "mem0-recovery-stage-" + hashlib.sha256(key.encode()).hexdigest()[:24]
                context = {
                    "user_id": user,
                    "source_client": client,
                    "scope": "project",
                    "project_id": packet["app_id"],
                    "session_id": packet["session_id"],
                }
                stage = {**context, "user_id": stage_user}
                metadata = {
                    "source": client.replace("-", "_") + "_plugin",
                    "type": "task_learning",
                    "capture_packet_id": packet_id,
                    "capture_batch": index,
                    "recovered_batch": True,
                    "author": user,
                }
                if not state.get("extracted"):
                    staged = inventory(api, stage_user, client)
                    if not staged:
                        result = api.request(
                            "POST",
                            "/memories",
                            {
                                **stage,
                                "messages": messages,
                                "infer": True,
                                "prompt": core.LOCAL_MEMORY_INSTRUCTIONS,
                                "metadata": metadata,
                            },
                        )
                        core.local_backend.acknowledged_count(result)
                        staged = inventory(api, stage_user, client)
                    state["facts"] = [row["memory"] for row in staged]
                    state["extracted"] = True
                    save_json(ledger_path, ledger)
                for fact in state["facts"]:
                    fact_key = hashlib.sha256((key + "\0" + fact).encode()).hexdigest()
                    if fact_key not in known and fact_key not in state["committed"]:
                        result = api.request(
                            "POST",
                            "/memories",
                            {
                                **context,
                                "infer": False,
                                "messages": [{"role": "user", "content": fact}],
                                "metadata": {**metadata, "recovery_key": fact_key},
                            },
                        )
                        if core.local_backend.acknowledged_count(result) != 1:
                            raise RuntimeError("Append-only promotion did not acknowledge exactly one fact")
                        known[fact_key] = result["results"][0]["id"]
                        report["new_facts"] += 1
                    state["committed"][fact_key] = known.get(fact_key) or state["committed"][fact_key]
                    save_json(ledger_path, ledger)
                for row in inventory(api, stage_user, client):
                    assert row["user_id"] == stage_user and stage_user.startswith("mem0-recovery-stage-")
                    api.request("DELETE", "/memories/" + quote(row["id"], safe=""), query=stage)
                acknowledgments[index] = f"local:{packet_id}:{index}:{len(state['facts'])}"
                with sqlite3.connect(directory / "evidence.sqlite3", timeout=30) as db:
                    db.execute(
                        "UPDATE flushes SET semantic_event_id=?,updated_at=? WHERE packet_id=?",
                        (json.dumps(acknowledgments), core.utc_now(), packet_id),
                    )
            with sqlite3.connect(directory / "evidence.sqlite3", timeout=30) as db:
                db.execute(
                    "UPDATE flushes SET status='semantic-succeeded',error='',updated_at=? WHERE packet_id=?",
                    (core.utc_now(), packet_id),
                )
            report["completed"] += 1
            report["empty"] += not bool(batches)
            print(
                json.dumps(
                    {
                        "client": client,
                        "packet": packet_id,
                        "status": "recovered",
                        "batches": len(batches),
                        "new_facts_so_far": report["new_facts"],
                    }
                ),
                flush=True,
            )
        except Exception as exc:
            report["failed"] += 1
            ledger.setdefault("errors", {})[packet_id] = type(exc).__name__ + ": " + str(exc)[:300]
            save_json(ledger_path, ledger)
            print(
                json.dumps(
                    {
                        "client": client,
                        "packet": packet_id,
                        "status": "retained-for-retry",
                        "error_type": type(exc).__name__,
                    }
                ),
                flush=True,
            )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not (args.backup / "manifest.json").is_file():
        raise RuntimeError("A completed private database/client backup is required")
    os.umask(0o077)
    connection = json.loads((Path.home() / ".mem0/connection.json").read_text())
    api = API(connection["api_url"], connection.get("api_key", ""))
    summaries = []
    for client, directory in roots(Path.home()).items():
        with delivery_lock(directory, blocking=True) as acquired:
            if not acquired:
                raise RuntimeError("Could not serialize recovery with live delivery")
            summaries.append(
                recover(
                    api,
                    connection["user_id"],
                    client,
                    directory,
                    args.backup / ("recovery-ledger-" + client + ".json"),
                    apply=args.apply,
                )
            )
    save_json(args.backup / ("recovery-result.json" if args.apply else "recovery-plan.json"), summaries)
    print(json.dumps({"recovery": summaries}), flush=True)


if __name__ == "__main__":
    main()
