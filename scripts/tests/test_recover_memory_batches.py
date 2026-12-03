import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("recovery", ROOT / "scripts/recover_memory_batches.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def test_recovery_extracts_in_isolation_and_promotes_append_only(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "evidence.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE flushes(packet_id TEXT,status TEXT,error TEXT,updated_at TEXT,semantic_event_id TEXT)"
        )
        conn.execute("INSERT INTO flushes VALUES('packet','error','offline','','[]')")
    packet = dict(packet_id="packet", app_id="project-a", session_id="session", semantic_event_id="[]")
    monkeypatch.setattr(
        r, "packets", lambda directory: [(packet, [[{"role": "user", "content": "confirmed convention"}]], "")]
    )
    rows = []
    calls = []

    class API:
        def request(self, method, path, body=None, query=None):
            calls.append((method, body, query))
            if method == "GET":
                return {"results": [row for row in rows if row["user_id"] == query["user_id"]]}
            if method == "DELETE":
                rows[:] = [row for row in rows if not path.endswith(row["id"])]
                return {}
            assert body["user_id"] != "real" or body["infer"] is False
            row = {
                "id": str(len(calls)),
                "user_id": body["user_id"],
                "memory": "confirmed convention",
                "metadata": body["metadata"],
            }
            rows.append(row)
            return {"results": [{"id": row["id"], "event": "ADD"}]}

    ledger = tmp_path / "ledger.json"
    first = r.recover(API(), "real", "codex", tmp_path, ledger, apply=True)
    second = r.recover(API(), "real", "codex", tmp_path, ledger, apply=True)
    assert first["new_facts"] == 1 and second["new_facts"] == 0
    assert len(rows) == 1 and rows[0]["user_id"] == "real"
    assert all(
        body["user_id"].startswith("mem0-recovery-stage-")
        for method, body, _ in calls
        if method == "POST" and body["infer"]
    )
    assert json.loads(ledger.read_text())["packets"]
