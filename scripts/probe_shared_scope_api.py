"""Cross-client scope probes. Creates and removes only this run's probe IDs."""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


def probe(endpoint, report):
    scripts = Path(__file__).resolve().parents[1] / "integrations/agent-plugin-core/python"
    sys.path.insert(0, str(scripts))
    from local_backend import api_key as resolve_api_key

    key = resolve_api_key()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-API-Key"] = key
    created = []
    journal = []
    token = "scope-probe-" + uuid4().hex
    clients = ["codex", "claude-code", "zcode", "hermes", "opencode", "openclaw"]

    def request(method, path, body=None, params=None, expected=200):
        url = endpoint.rstrip("/") + "/v1/shared-memory" + path
        if params:
            url += "?" + urlencode(params)
        try:
            with urlopen(Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers, method=method), timeout=120) as response:
                status, result = response.status, json.loads(response.read())
        except HTTPError as exc:
            status, result = exc.code, json.loads(exc.read())
        assert status == expected, (method, path, status, result)
        return result

    def context(client="codex", scope="auto", project=None, **extra):
        return {"user_id": token, "source_client": client, "project_id": project or token,
                "session_id": "s1", "scope": scope, **extra}

    def add(scope, client="codex", **extra):
        ctx = context(client, scope, **extra)
        response = request("POST", "/memories", {**ctx, "infer": False,
                           "metadata": {"type": "scope_probe", "probe_id": token},
                           "messages": [{"role": "user", "content": f"{token} {scope} {client} acceptance fact"}]})
        ids = [row["id"] for row in response["results"] if row.get("id")]
        assert ids
        created.extend((memory_id, ctx) for memory_id in ids)
        return ids[0]

    error = None
    try:
        assert request("GET", "/policy")["version"] == "shared-v2"
        shared_ids = {add("project", client) for client in clients}
        personal = add("personal")
        private = add("private")
        session = add("session")
        other = add("project", project=token + "-other")
        for client in clients:
            response = request("GET", "/memories", params={**context(client), "top_k": 1000})
            ids = {row["id"] for row in response["results"]}
            assert shared_ids | {personal, other} <= ids
            assert not ids & {private, session}
            search = request("POST", "/search", {**context(client), "query": token, "top_k": 100, "threshold": 0})
            ids = {row["id"] for row in search["results"]}
            assert shared_ids | {personal, other} <= ids
            assert not ids & {private, session}
            selected = request("POST", "/search", {**context(client, "project"), "query": token,
                                                     "top_k": 100, "threshold": 0})
            assert {row["id"] for row in selected["results"]} == shared_ids
            journal.append({"client": client, "default_global_recall": "passed", "optional_project_filter": "passed",
                            "private_session_exclusion": "passed"})
        request("GET", f"/memories/{private}", params=context(scope="private"))
        request("GET", f"/memories/{private}", params=context("hermes", "private"), expected=403)
        result = request("GET", f"/memories/{session}", params=context(scope="session"))
        assert result["run_id"] == "codex:s1"
        assert result["expiration_date"] == (datetime.now(timezone.utc).date() + timedelta(days=7)).isoformat()
        request("GET", f"/memories/{session}", params=context(scope="session", session_id="s2"), expected=403)
        global_rows = request("POST", "/search", {**context(scope="global"), "query": token, "top_k": 1000, "threshold": 0})
        global_ids = {row["id"] for row in global_rows["results"]}
        assert shared_ids | {personal, other} <= global_ids
        assert not global_ids & {private, session}
        request("PUT", f"/memories/{private}", {"text": "should not change"}, context(), expected=403)
        request("DELETE", "/memories", params={**context(scope="global"), "confirm": True}, expected=400)
    except Exception as exc:
        error = str(exc)
    finally:
        cleanup_errors = []
        for memory_id, ctx in created:
            try:
                request("DELETE", f"/memories/{memory_id}", params=ctx)
                request("GET", f"/memories/{memory_id}", params=ctx, expected=404)
            except Exception as exc:
                cleanup_errors.append({"id": memory_id, "error": str(exc)})
        result = {"endpoint": endpoint, "probe_id": token, "created_ids": [item[0] for item in created],
                  "checks": journal, "error": error, "cleanup_errors": cleanup_errors,
                  "status": "passed" if not error and not cleanup_errors else "failed"}
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"status": result["status"], "report": str(report), "clients": len(journal),
                          "probe_count": len(created), "error": error, "cleanup_errors": cleanup_errors}, ensure_ascii=False))
        if error or cleanup_errors:
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    probe(args.endpoint, args.report)
