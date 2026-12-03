"""Probe installed transports using disposable users, never the user's memories.

Three installed Python MCP servers remain read-only. API fixtures use infer=False;
Hermes and JavaScript probes load the providers selected by installed host paths.
This establishes transport compatibility, not full interactive host lifecycle proof.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

USER_PREFIX = "installed-probe-user-"


def normalize_endpoint(value):
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path.strip("/")):
        raise ValueError("endpoint must be an HTTP(S) service origin without credentials, query or path")
    return value.rstrip("/")


class API:
    def __init__(self, endpoint, key=""):
        self.endpoint, self.key = normalize_endpoint(endpoint), key

    def request(self, method, path, body=None, query=None):
        url = self.endpoint + "/v1/shared-memory" + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["X-API-Key"] = self.key
        wire = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                      headers=headers, method=method)
        with urllib.request.urlopen(wire, timeout=60) as response:
            return json.load(response)


def context(user, project=None, scope="global"):
    if not user.startswith(USER_PREFIX):
        raise ValueError("Only a disposable probe user may be used")
    values = {"user_id": user, "source_client": "codex", "scope": scope}
    if project:
        values["project_id"] = project
    return values


def cleanup_user(api, user, projects):
    """Check the complete random-user inventory before any mutation."""
    scope = context(user)
    rows = api.request("GET", "/memories", query={**scope, "top_k": 10000, "show_expired": "true"})["results"]
    if len(rows) >= 10000:
        raise RuntimeError("Probe inventory exceeded the complete cleanup window")
    for row in rows:
        project = (row.get("metadata") or {}).get("project_id")
        if row.get("user_id") != user or row.get("scope") != "project" or project not in projects:
            raise RuntimeError("Refusing cleanup: inventory contains a record outside the disposable user/projects")
    for row in rows:
        api.request("DELETE", "/memories/" + urllib.parse.quote(row["id"], safe=""),
                    query=context(user, row["metadata"]["project_id"], "project"))
    remaining = api.request("GET", "/memories", query={**scope, "top_k": 10000, "show_expired": "true"})["results"]
    if remaining:
        raise RuntimeError("Disposable probe cleanup left records behind")
    return [row["id"] for row in rows]


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {} if default is None else default


def package_root(value):
    path = Path(urllib.parse.unquote(value.removeprefix("file://"))).expanduser().resolve()
    if path.is_file():
        path = path.parent
    if path.name == "dist":
        path = path.parent
    return path


def resolve_paths(installation, home):
    result = {name: Path(installation[name]).expanduser().resolve() for name in ("codex", "claude-code", "zcode")}
    result["python"] = str(installation["python"])
    result["hermes"] = Path(installation.get("hermes_path") or home / ".hermes/hermes-agent/plugins/memory/mem0")
    result["hermes_python"] = str(installation.get("hermes_python") or home / ".hermes/hermes-agent/venv/bin/python")
    for name, config, candidates in (
        ("opencode", home / ".config/opencode/opencode.json", lambda data: data.get("plugin", [])),
        ("openclaw", home / ".openclaw/openclaw.json", lambda data: data.get("plugins", {}).get("load", {}).get("paths", [])),
    ):
        configured = [value for value in candidates(read_json(config))
                      if isinstance(value, str) and (value.startswith("/") or value.startswith("file://"))
                      and "mem0" in value.lower()]
        explicit = installation.get(name + "_path")
        if explicit:
            selected = package_root(explicit)
            if configured and selected not in [package_root(value) for value in configured]:
                raise RuntimeError(f"{name} installation report does not match the host's selected plugin path")
        elif len(configured) == 1:
            selected = package_root(configured[0])
        else:
            raise RuntimeError(f"Cannot establish the installed {name} local plugin path")
        result[name] = selected
    return result


def clean_environment(home, endpoint, user, settings, connection):
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_", "PROBE_"))}
    env.update(HOME=str(home), MEM0_MODE="self-hosted", MEM0_SCOPE_POLICY="shared-v2", MEM0_USER_ID=user,
               MEM0_API_URL=endpoint, MEM0_SETTINGS_FILE=str(settings), MEM0_CONNECTION_FILE=str(connection),
               MEM0_TELEMETRY="false")
    return env


def run_process(command, env, *, source=None, cwd=None):
    result = subprocess.run(command, env=env, input=source, cwd=cwd, text=True, capture_output=True, timeout=90)
    if result.returncode:
        # Never echo subprocess environment or credential-bearing arguments.
        raise RuntimeError(f"Provider process failed ({result.returncode}): {result.stderr[-1500:]}")
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def probe_python(client, plugin, python, env, workspace, query, project_a, markers):
    server = plugin / "core/mcp_server.py"
    if not server.is_file():
        raise RuntimeError("Installed plugin is missing the official MCP entry")
    child = {**env, "MEM0_PROJECT_ID": workspace.name, "CLAUDE_PROJECT_DIR": str(workspace),
             "PLUGIN_DATA": str(workspace / client), "CLAUDE_PLUGIN_DATA": str(workspace / client),
             "MEM0_CODE_DATA_DIR": str(workspace / client)}
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    for identifier, arguments in ((3, {"query": query, "top_k": 20}),
                                  (4, {"query": query, "top_k": 20, "project_id": project_a})):
        messages.append({"jsonrpc": "2.0", "id": identifier, "method": "tools/call", "params": {
            "name": "search_memories", "arguments": arguments,
            "_meta": {"x-codex-turn-metadata": {"workspaces": {str(workspace): {}}}},
        }})
    responses = run_process([python, str(server)], child,
                            source="".join(json.dumps(item) + "\n" for item in messages), cwd=workspace)
    replies = {reply.get("id"): reply for reply in responses}
    tools = replies[2]["result"]["tools"]
    if len(tools) != 1 or tools[0]["name"] != "search_memories" or not tools[0]["annotations"]["readOnlyHint"]:
        raise RuntimeError("Installed MCP is not the expected upstream read-only search surface")
    rendered = []
    for identifier in (3, 4):
        result = replies[identifier]["result"]
        if result.get("isError"):
            raise RuntimeError("Installed search tool returned an error")
        rendered.append("\n".join(block.get("text", "") for block in result.get("content", [])))
    if not all(marker in rendered[0] for marker in markers):
        raise RuntimeError("Default MCP search did not recall both disposable projects")
    if markers[0] not in rendered[1] or markers[1] in rendered[1]:
        raise RuntimeError("Explicit MCP project selector did not narrow to the requested project")
    return {"client": client, "path": str(plugin), "core_sha256": hashlib.sha256((plugin / "core/memory_core.py").read_bytes()).hexdigest(),
            "readonly_mcp": True, "global_cross_project": True, "optional_project": True, "status": "passed"}


def probe_hermes(paths, env, query, user, project_a, project_b, ids, key):
    source = '''
import importlib,json,os,sys,types
package=types.ModuleType("installed_hermes_probe")
package.__path__=[os.environ["PROBE_HERMES_PATH"]]
sys.modules[package.__name__]=package
module=importlib.import_module(package.__name__+"._backend")
shared=importlib.import_module(package.__name__+"._shared_scope")
backend=module.SelfHostedBackend(os.environ.get("PROBE_KEY",""),os.environ["MEM0_API_URL"])
assert str(backend._client.base_url).rstrip("/")==os.environ["MEM0_API_URL"]
backend._scope_project_id=os.environ["PROBE_PROJECT_B"]
try:
    rows=backend.search(os.environ["PROBE_QUERY"],filters={"user_id":os.environ["MEM0_USER_ID"]},top_k=20)
    assert set(json.loads(os.environ["PROBE_IDS"])) <= {row["id"] for row in rows}, "Hermes cross-project recall incomplete"
    with shared.tool_context({"project_id":os.environ["PROBE_PROJECT_A"]}):
        selected=backend.search(os.environ["PROBE_QUERY"],filters={"user_id":os.environ["MEM0_USER_ID"]},top_k=20)
    assert {row["id"] for row in selected}=={json.loads(os.environ["PROBE_IDS"])[0]}, "Hermes project selector mismatch"
    print(json.dumps({"client":"hermes","global_cross_project":True,"optional_project":True,"status":"passed"}))
finally:
    backend.close()
'''
    child = {**env, "PROBE_HERMES_PATH": str(paths["hermes"]), "PROBE_QUERY": query, "PROBE_IDS": json.dumps(ids),
             "PROBE_PROJECT_A": project_a, "PROBE_PROJECT_B": project_b, "PROBE_KEY": key}
    result = run_process([paths["hermes_python"], "-c", source], child)[0]
    result["path"] = str(paths["hermes"])
    return result


def probe_javascript(paths, bun, env, query, user, project_a, project_b, ids, key):
    files = {"code": paths["opencode"] / "self-hosted.ts", "claw": paths["openclaw"] / "providers.ts",
             "scope": paths["openclaw"].parent / "agent-plugin-core/typescript/src/shared-scope.ts"}
    if not all(path.is_file() for path in files.values()):
        raise RuntimeError("Configured JavaScript packages are missing their local provider sources")
    source = '''
const {SelfHostedMemoryClient}=await import(process.env.PROBE_CODE);
const {SelfHostedProvider}=await import(process.env.PROBE_CLAW);
const {withSharedContext}=await import(process.env.PROBE_SCOPE);
const endpoint=process.env.MEM0_API_URL,user=process.env.MEM0_USER_ID,query=process.env.PROBE_QUERY;
const expected=JSON.parse(process.env.PROBE_IDS),a=process.env.PROBE_PROJECT_A,b=process.env.PROBE_PROJECT_B;
const original=globalThis.fetch;
globalThis.fetch=(input,options)=>{
    const target=new URL(typeof input==="string"||input instanceof URL?input:input.url);
    if(target.origin!==endpoint||!target.pathname.startsWith("/v1/shared-memory/"))throw new Error("Provider escaped the selected local endpoint");
    return original(input,options);
};
const code=new SelfHostedMemoryClient(endpoint,user,process.env.PROBE_KEY||"");
code.sharedContext={project_id:b,sessionKey:"installed-probe"};
const claw=new SelfHostedProvider(endpoint,process.env.PROBE_KEY||"");
const context={project_id:b,sessionKey:"installed-probe",agentId:"main"};
const allCode=(await code.search(query,{filters:{user_id:user},topK:20,threshold:0})).results;
const oneCode=(await code.search(query,{filters:{user_id:user,app_id:a,scope:"project"},topK:20,threshold:0})).results;
const allClaw=await withSharedContext(context,()=>claw.search(query,{user_id:user,top_k:20,threshold:0}));
const oneClaw=await withSharedContext(context,()=>claw.search(query,{user_id:user,scope:"project",project_id:a,top_k:20,threshold:0}));
for(const [client,all,selected] of [["opencode",allCode,oneCode],["openclaw",allClaw,oneClaw]]){
    if(!expected.every(id=>all.some(row=>row.id===id)))throw new Error(client+" cross-project recall incomplete");
    if(selected.length!==1||selected[0].id!==expected[0])throw new Error(client+" project selector mismatch");
    console.log(JSON.stringify({client,global_cross_project:true,optional_project:true,status:"passed"}));
}
'''
    child = {**env, "PROBE_CODE": str(files["code"]), "PROBE_CLAW": str(files["claw"]), "PROBE_SCOPE": str(files["scope"]),
             "PROBE_QUERY": query, "PROBE_IDS": json.dumps(ids), "PROBE_PROJECT_A": project_a,
             "PROBE_PROJECT_B": project_b, "PROBE_KEY": key}
    results = run_process([bun, "run", "-"], child, source=source, cwd=paths["opencode"])
    for result in results:
        result["path"] = str(paths[result["client"]])
    return results


def run(args):
    installation = read_json(args.installation_report)
    paths = resolve_paths(installation, Path.home())
    endpoint = normalize_endpoint(args.endpoint)
    connection = read_json(Path.home() / ".mem0/connection.json")
    key = os.environ.get("MEM0_API_KEY") or connection.get("api_key") or ""
    user, nonce = USER_PREFIX + uuid4().hex, uuid4().hex
    projects = ["installed-probe-project-a-" + nonce, "installed-probe-project-b-" + nonce]
    markers = ["probe_marker_A_" + nonce, "probe_marker_B_" + nonce]
    query = "Installed shared memory transport verification " + nonce
    report = {"endpoint": endpoint, "user": user, "projects": projects, "checks": [], "created_ids": [],
              "boundary": "Installed transports and provider modules; no full interactive agent conversations"}
    api = API(endpoint, key)
    try:
        with tempfile.TemporaryDirectory(prefix="mem0-installed-probe-") as directory:
            home = Path(directory)
            (home / ".mem0").mkdir()
            settings = home / ".mem0/settings.json"
            settings.write_text(json.dumps({"mode": "self-hosted", "scope_policy": "shared-v2", "api_url": endpoint, "user_id": user}))
            secret = home / ".mem0/connection.json"
            descriptor = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as handle:
                json.dump({"mode": "self-hosted", "api_url": endpoint, "user_id": user, "api_key": key}, handle)
            env = clean_environment(home, endpoint, user, settings, secret)
            workspace = home / projects[1]
            workspace.mkdir()
            for project, marker in zip(projects, markers):
                result = api.request("POST", "/memories", {**context(user, project, "project"), "infer": False,
                    "messages": [{"role": "user", "content": query + ": " + marker}],
                    "metadata": {"type": "transport_probe", "source": "installed-client-probe"}})
                report["created_ids"].extend(row["id"] for row in result["results"])
            if len(report["created_ids"]) != 2:
                raise RuntimeError("Expected exactly two disposable API fixture memories")
            with ThreadPoolExecutor(max_workers=3) as pool:
                pending = {name: pool.submit(probe_python, name, paths[name], paths["python"], env,
                            workspace, query, projects[0], markers) for name in ("codex", "claude-code", "zcode")}
                for name, future in pending.items():
                    try:
                        report["checks"].append(future.result())
                    except Exception as exc:
                        report["checks"].append({"client": name, "status": "failed", "error": str(exc)})
            try:
                report["checks"].append(probe_hermes(paths, env, query, user, *projects, report["created_ids"], key))
            except Exception as exc:
                report["checks"].append({"client": "hermes", "status": "failed", "error": str(exc)})
            try:
                bun = args.bun or shutil.which("bun") or "/tmp/mem0-tooling/bun"
                report["checks"].extend(probe_javascript(paths, str(bun), env, query, user, *projects, report["created_ids"], key))
            except Exception as exc:
                report["checks"].extend({"client": name, "status": "failed", "error": str(exc)}
                                        for name in ("opencode", "openclaw"))
    except Exception as exc:
        report["error"] = str(exc)
    finally:
        try:
            deleted = cleanup_user(api, user, set(projects))
            report["cleanup"] = {"deleted_ids": deleted, "remaining": 0, "ok": True}
        except Exception as exc:
            report["cleanup"] = {"ok": False, "error": str(exc)}
        report["status"] = ("passed" if not report.get("error") and report["cleanup"]["ok"]
                            and len(report["checks"]) == 6 and all(item["status"] == "passed" for item in report["checks"])
                            else "failed")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-report", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8888")
    parser.add_argument("--bun", help="Bun binary; defaults to PATH or /tmp/mem0-tooling/bun")
    report = run(parser.parse_args())
    print(json.dumps({"status": report["status"], "clients": len(report["checks"]), "user": report["user"],
                      "cleanup_ok": report["cleanup"]["ok"]}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
