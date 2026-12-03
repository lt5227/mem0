"""Real-service lifecycle checks through installed hook adapters, using one disposable account.

This does not drive GUI windows or replace a host-level interactive acceptance run.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from probe_installed_scope_clients import API

PYTHON = os.environ.get("MEM0_PYTHON", sys.executable)
ROOT = Path(__file__).resolve().parents[1]


def run(args):
    home = Path.home()
    connection = json.loads((home / ".mem0/connection.json").read_text())
    api = API(connection["api_url"], connection.get("api_key", ""))
    nonce = uuid4().hex[:12]
    user = "mem0-lifecycle-" + nonce
    report = {
        "user": user,
        "endpoint": connection["api_url"],
        "boundary": "installed native hook entrypoints and registered provider hooks; GUI not driven",
        "checks": [],
    }
    with tempfile.TemporaryDirectory(prefix="mem0-lifecycle-") as temporary:
        temp = Path(temporary)
        config = temp / "connection.json"
        config.write_text(json.dumps({**connection, "user_id": user}))
        config.chmod(0o600)
        settings = temp / "settings.json"
        settings.write_text(
            json.dumps(
                {
                    "mode": "self-hosted",
                    "scope_policy": "shared-v2",
                    "user_id": user,
                    "auto_save": True,
                    "auto_search": True,
                    "native_memory_sync": False,
                }
            )
        )
        base = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_"))
        }
        base.update(
            MEM0_MODE="self-hosted",
            MEM0_API_URL=connection["api_url"],
            MEM0_HOST=connection["api_url"],
            MEM0_USER_ID=user,
            MEM0_CONNECTION_FILE=str(config),
            MEM0_SETTINGS_FILE=str(settings),
            MEM0_SCOPE_POLICY="shared-v2",
            MEM0_TELEMETRY="false",
            MEM0_CODE_IDLE_FLUSH_SECONDS="0",
            MEM0_PROJECT_ID="lifecycle-project-a",
            MEM0_OUTBOX_DIR=str(temp / "outbox"),
            MEM0_API_KEY=connection.get("api_key", ""),
        )
        try:
            for client, plugin, entry in [
                ("codex", home / ".codex/plugins/cache/mem0-plugins/mem0/0.3.3", "hooks/adapter.py"),
                ("claude-code", home / ".claude/plugins/cache/mem0-plugins/mem0/0.3.3", "adapters/claude/hook.py"),
                ("cursor", home / ".claude/plugins/cache/mem0-plugins/mem0/0.3.3", "core/cursor_hooks.py"),
                ("zcode", home / ".zcode/cli/plugins/cache/mem0-plugins/mem0/0.3.3+local.3", "adapters/zcode/hook.py"),
            ]:
                data = temp / client
                workspace = temp / "lifecycle-project-a"
                workspace.mkdir(exist_ok=True)
                env = {**base, "MEM0_CODE_DATA_DIR": str(data), "MEM0_PROJECT_ID": "lifecycle-project-a"}

                def invoke(action, payload, extra=()):
                    result = subprocess.run(
                        [PYTHON, str(plugin / entry), action, *extra],
                        input=json.dumps(payload),
                        env=env,
                        cwd=workspace,
                        text=True,
                        capture_output=True,
                        timeout=90,
                    )
                    if result.returncode:
                        raise RuntimeError(client + " hook failed: " + result.stderr[-300:])
                    return result.stdout

                token = "SaffronLantern" + nonce + client.replace("-", "")
                prompt = f"The team has confirmed the {token} release checklist: run the regression suite before tagging a release, and document the result. Keep this as a durable project convention."
                payload = {
                    "session_id": client + "-" + nonce,
                    "cwd": str(workspace),
                    "conversation_id": client + "-" + nonce,
                    "workspace_roots": [str(workspace)],
                }
                cursor = client == "cursor"
                invoke("sessionStart" if cursor else "session-start", payload)
                invoke("beforeSubmitPrompt" if cursor else "user-prompt", {**payload, "prompt": prompt})
                answer = f"Confirmed: the reusable release checklist is named {token}; regression tests and documented evidence are required before each release tag."
                if cursor:
                    invoke("afterAgentResponse", {**payload, "text": answer})
                    invoke("stop", {**payload, "text": answer})
                else:
                    invoke("stop", {**payload, "last_assistant_message": answer})
                    if client != "zcode":
                        invoke("flush", {**payload, "last_assistant_message": answer}, ("--reason", "session-end"))
                deadline = time.time() + 120
                while time.time() < deadline:
                    with sqlite3.connect(data / "evidence.sqlite3") as db:
                        states = [row[0] for row in db.execute("SELECT status FROM flushes")]
                    if states and all(state == "semantic-succeeded" for state in states):
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError(client + " automatic delivery not acknowledged")
                rows = api.request(
                    "GET",
                    "/memories",
                    query={"user_id": user, "source_client": client, "scope": "global", "top_k": 1000},
                )["results"]
                matched = [row for row in rows if token.lower() in row["memory"].lower()]
                if not matched:
                    raise RuntimeError(client + " extraction did not preserve the confirmed canary")
                # A new session in another project must inject automatic relevant context.
                other = temp / "lifecycle-project-b"
                other.mkdir(exist_ok=True)
                env["MEM0_PROJECT_ID"] = "lifecycle-project-b"
                next_payload = {
                    **payload,
                    "session_id": client + "-read-" + nonce,
                    "cwd": str(other),
                    "workspace_roots": [str(other)],
                }
                invoke("sessionStart" if cursor else "session-start", next_payload)
                target_client = {"claude-code": "codex", "cursor": "claude-code", "zcode": "cursor"}.get(client, client)
                recall_token = "SaffronLantern" + nonce + target_client.replace("-", "")
                recalled = invoke(
                    "beforeSubmitPrompt" if cursor else "user-prompt",
                    {**next_payload, "prompt": f"What is the confirmed {recall_token} release checklist?"},
                )
                if cursor:
                    recalled = invoke(
                        "postToolUse",
                        {**next_payload, "tool_name": "Read", "tool_input": {}, "tool_output": "acceptance fixture"},
                    )
                    if "additional_context" not in recalled:
                        raise RuntimeError("Cursor native context contract missing")
                if recall_token.lower() not in recalled.lower():
                    raise RuntimeError(client + " automatic cross-project recall missing")
                report["checks"].append(
                    {
                        "client": client,
                        "auto_capture": True,
                        "infer": True,
                        "cross_project_recall": True,
                        "cross_agent_recall": client != "codex",
                        "native_entry": str(plugin / entry),
                        "facts": len(matched),
                        "status": "passed",
                    }
                )
                print(json.dumps({"client": client, "status": "passed", "facts": len(matched)}), flush=True)
            codex_entry = home / ".codex/plugins/cache/mem0-plugins/mem0/0.3.3/hooks/adapter.py"
            cross_env = {**base, "MEM0_CODE_DATA_DIR": str(temp / "codex"), "MEM0_PROJECT_ID": "lifecycle-project-b"}
            cross_payload = {
                "session_id": "codex-cross-" + nonce,
                "cwd": str(temp / "lifecycle-project-b"),
                "prompt": f"What is the confirmed SaffronLantern{nonce}zcode release checklist?",
            }
            cross = subprocess.run(
                [PYTHON, str(codex_entry), "user-prompt"],
                input=json.dumps(cross_payload),
                env=cross_env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            if f"SaffronLantern{nonce}zcode".lower() not in cross.stdout.lower():
                raise RuntimeError("Codex cross-agent automatic recall failed")
            report["checks"][0]["cross_agent_recall"] = True
            # JS and Hermes use their registered native provider hooks.
            extra = {**base, "PROBE_USER": user, "PROBE_NONCE": nonce, "PROBE_ROOT": str(ROOT), "PROBE_PYTHON": PYTHON}
            for name, command in [
                (
                    "hermes",
                    [
                        str(home / ".hermes/hermes-agent/venv/bin/python"),
                        str(ROOT / "scripts/verify_hermes_lifecycle.py"),
                    ],
                ),
                ("javascript", ["/opt/homebrew/bin/node", str(ROOT / "scripts/verify_js_lifecycle.mjs")]),
            ]:
                result = subprocess.run(command, env=extra, text=True, capture_output=True, timeout=240)
                if result.returncode:
                    raise RuntimeError(name + " lifecycle: " + result.stdout[-500:] + result.stderr[-1500:])
                for line in result.stdout.splitlines():
                    try:
                        item = json.loads(line)
                        if "client" in item:
                            report["checks"].append(item)
                            print(json.dumps(item), flush=True)
                    except ValueError:
                        pass
            # Every source's automatically captured fact must be searchable by every other source.
            for client in ["codex", "claude-code", "cursor", "zcode", "hermes", "opencode", "openclaw"]:
                rows = api.request(
                    "POST",
                    "/search",
                    {
                        "user_id": user,
                        "source_client": client,
                        "scope": "global",
                        "project_id": "lifecycle-project-b",
                        "query": "SaffronLantern"
                        + nonce
                        + " release checklist regression suite before tagging release",
                        "top_k": 20,
                        "automatic": True,
                    },
                )["results"]
                if not rows:
                    raise RuntimeError(client + " cross-agent search returned no relevant canary")
                selected = api.request(
                    "POST",
                    "/search",
                    {
                        "user_id": user,
                        "source_client": client,
                        "scope": "project",
                        "project_id": "lifecycle-project-b",
                        "query": "SaffronLantern" + nonce + " release checklist",
                        "top_k": 20,
                    },
                )["results"]
                if selected:
                    raise RuntimeError(client + " explicit project filter leaked project A")
            report["status"] = "passed"
        except Exception as exc:
            report.update(status="failed", error=str(exc))
            print(json.dumps({"status": "failed", "error": str(exc)}), flush=True)
        finally:
            rows = api.request(
                "GET",
                "/memories",
                query={
                    "user_id": user,
                    "source_client": "codex",
                    "scope": "global",
                    "top_k": 10000,
                    "show_expired": "true",
                },
            )["results"]
            for row in rows:
                if row.get("user_id") != user or not user.startswith("mem0-lifecycle-"):
                    raise RuntimeError("Unsafe cleanup")
                api.request(
                    "DELETE",
                    "/memories/" + quote(row["id"], safe=""),
                    query={
                        "user_id": user,
                        "source_client": "codex",
                        "scope": row["scope"],
                        "project_id": (row.get("metadata") or {}).get("project_id", ""),
                    },
                )
            report["cleanup"] = {
                "deleted": len(rows),
                "remaining": len(
                    api.request(
                        "GET",
                        "/memories",
                        query={"user_id": user, "source_client": "codex", "scope": "global", "top_k": 10000},
                    )["results"]
                ),
            }
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    raise SystemExit(run(parser.parse_args()))
