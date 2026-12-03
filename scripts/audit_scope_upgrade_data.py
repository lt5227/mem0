"""Prove every baseline memory still has its original ID, payload and vector."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def audit(backup, database, endpoint, report):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integrations/agent-plugin-core/python"))
    from local_backend import api_key as resolve_api_key

    inspected = json.loads(subprocess.check_output(["docker", "inspect", "mem0-runtime-postgres-1"]))[0]
    env = dict(value.split("=", 1) for value in inspected["Config"]["Env"] if "=" in value)
    sql = ("SELECT id::text, encode(sha256(convert_to(payload::text, 'UTF8')), 'hex'), "
           "encode(sha256(convert_to(vector::text, 'UTF8')), 'hex'), "
           "COALESCE(payload->>'user_id',''), COALESCE(payload->>'agent_id',''), COALESCE(payload->>'run_id','') "
           "FROM memories_qwen37_1024 ORDER BY id")
    raw = subprocess.check_output(["docker", "exec", "mem0-runtime-postgres-1", "psql", "-U",
                                   env.get("POSTGRES_USER", "postgres"), "-d", database, "-At", "-F", "\t", "-c", sql], text=True)
    current = {row[0]: row for row in (line.split("\t") for line in raw.splitlines())}
    baseline = json.loads((backup / "memory-fingerprints.json").read_text())
    missing, changed, unreadable = [], [], []
    key = resolve_api_key()
    headers = {"X-API-Key": key} if key else {}
    for original in baseline:
        row = current.get(original["id"])
        if row is None:
            missing.append(original["id"])
            continue
        if row[1:3] != [original["payload_sha256"], original["vector_sha256"]]:
            changed.append(original["id"])
        user, agent, run = row[3:6]
        context = {"user_id": user, "source_client": "codex", "scope": "legacy"}
        if ":agent:" in user:
            context.update(source_client="openclaw", scope="private")
        elif agent.startswith("project:"):
            context.update(scope="project", project_id=agent[8:])
        elif agent == "shared:personal":
            context["scope"] = "personal"
        url = endpoint.rstrip("/") + "/v1/shared-memory/memories/" + original["id"] + "?" + urlencode(context)
        try:
            with urlopen(Request(url, headers=headers), timeout=30) as response:
                memory = json.loads(response.read())
                assert memory["id"] == original["id"] and memory.get("memory") is not None
        except Exception as exc:
            unreadable.append({"id": original["id"], "error": str(exc)})
    result = {"database": database, "endpoint": endpoint, "baseline_count": len(baseline),
              "current_count": len(current), "missing_ids": missing, "changed_payload_or_vectors": changed,
              "unreadable": unreadable, "status": "passed" if not missing and not changed and not unreadable else "failed"}
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))
    if result["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--report", type=Path, required=True)
    options = parser.parse_args()
    audit(options.backup, options.database, options.endpoint, options.report)
