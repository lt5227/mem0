#!/usr/bin/env python3
"""Install portable client assets and generate per-agent configuration snippets.

Existing agent configuration files are not overwritten. Credentials are read
from the recipient's own .env and written only to recipient-owned files.
"""

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))
from mem0ctl import read_env  # noqa: E402


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        shutil.copy2(path, path.with_name(path.name + ".backup-" + stamp))
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    path.chmod(0o600)


def configure(home, env_file, api_url=None):
    os.umask(0o077)
    env = read_env(env_file)
    key = env.get("ADMIN_API_KEY", "")
    auth_disabled = env.get("AUTH_DISABLED", "false").lower() == "true"
    if not auth_disabled and (not key or key.startswith("GENERATE_")):
        raise ValueError("Initialize the package .env first")
    if auth_disabled and key.startswith("GENERATE_"):
        key = ""
    user = env.get("MEM0_CLIENT_USER_ID", "local-user")
    url = api_url or "http://127.0.0.1:" + env.get("MEM0_API_PORT", "8888")
    target = home / ".mem0/portable-shared-v2"
    manifests = {"codex": ".codex-plugin", "claude-code": ".claude-plugin", "zcode": ".zcode-plugin"}
    versions = {}
    for client, directory in manifests.items():
        source = PACKAGE / "clients/plugins" / client
        versions[client] = json.loads((source / directory / "plugin.json").read_text())["version"]
        if not (source / "core/mcp_server.py").is_file():
            raise ValueError(f"Missing official Mem0 runtime for {client}")
    # Replace only this package's managed assets. Keeping stale scripts in a
    # merged directory would leave both runtimes available after an upgrade.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    backup = target / "backups" / stamp
    if (target / "plugins").exists():
        backup.mkdir(parents=True, mode=0o700)
        (target / "plugins").rename(backup / "plugins")
    shutil.copytree(PACKAGE / "clients/plugins", target / "plugins", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
    connection = {"mode": "self-hosted", "api_key": key, "user_id": user, "api_url": url}
    write_json(home / ".mem0/connection.json", connection)
    settings_path = home / ".mem0/settings.json"
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    settings.update(mode="self-hosted", api_url=url, user_id=user, scope_policy="shared-v2", default_scope="auto", global_search=False,
                    sensitive_policy="reject")
    for name in ("auto_save", "auto_search", "native_memory_sync"):
        settings.setdefault(name, True)
    write_json(settings_path, settings)
    generated = target / "generated"
    for client in ("codex", "claude-code", "zcode"):
        marketplace = target / (client + "-marketplace")
        installed = marketplace / "plugins/mem0"
        if installed.exists():
            plugin_backup = backup / (client + "-marketplace")
            plugin_backup.mkdir(parents=True, mode=0o700)
            installed.rename(plugin_backup / "mem0")
        shutil.copytree(target / "plugins" / client, marketplace / "plugins/mem0", dirs_exist_ok=True)
        name = "mem0-local-" + client
        catalog = {"name": name, "owner": {"name": "Mem0 local distribution"},
                   "interface": {"displayName": "Mem0 local self-hosted"},
                   "plugins": [{"name": "mem0", "source": {"source": "local", "path": "./plugins/mem0"},
                                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                                "category": "Productivity"}]}
        write_json(marketplace / ".agents/plugins/marketplace.json", catalog)
        # Claude-compatible hosts use the string source representation.
        claude_catalog = {"name": name, "owner": catalog["owner"],
                          "plugins": [{"name": "mem0", "source": "./plugins/mem0", "version": versions[client]}]}
        write_json(marketplace / ".claude-plugin/marketplace.json", claude_catalog)
        write_json(marketplace / ".codex-plugin/marketplace.json", catalog)
        plugin = marketplace / "plugins/mem0"
        root_env = {"codex": "PLUGIN_ROOT", "claude-code": "CLAUDE_PLUGIN_ROOT", "zcode": "ZCODE_PLUGIN_ROOT"}[client]
        write_json(generated / (client + "-mcp.json"), {"mcpServers": {"mem0": {
            "command": "python3", "args": [str(plugin / "core/mcp_server.py")],
            "env": {root_env: str(plugin), "MEM0_MODE": "self-hosted", "MEM0_SCOPE_POLICY": "shared-v2",
                    "MEM0_API_URL": url, "MEM0_USER_ID": user,
                    "MEM0_CONNECTION_FILE": str(home / ".mem0/connection.json"),
                    "MEM0_SETTINGS_FILE": str(settings_path),
                    "MEM0_CODE_DATA_DIR": str(target / "client-data" / client)}}}})
    write_json(generated / "opencode.json", {"plugin": [str(target / "plugins/opencode-plugin")]})
    write_json(generated / "openclaw.json", {"plugins": {
        "allow": ["openclaw-mem0"], "load": {"paths": [str(target / "plugins/openclaw")]},
        "slots": {"memory": "openclaw-mem0"}, "entries": {"openclaw-mem0": {"enabled": True, "config": {
            "mode": "self-hosted", "baseUrl": url, "apiKey": key, "userId": user,
            "autoRecall": True, "autoCapture": True,
            "skills": {"triage": {"enabled": True}, "recall": {"enabled": True},
                       "dream": {"enabled": True, "auto": False}}}}}}})
    write_json(generated / "hermes-mem0.json", {"mode": "platform", "host": url, "api_key": key,
                                                "user_id": user, "agent_id": "hermes"})
    print(json.dumps({"installed_assets": str(target), "generated_configs": str(generated),
                      "next": "Follow docs/AGENTS.md; existing agent configs were not overwritten"}))
    return target


def patch_hermes(plugin_root, payload):
    import importlib.util

    # The package includes the same guarded installer used by the local checkout.
    module_path = Path(__file__).with_name("patch_hermes_shared_scope.py")
    if not module_path.exists():
        module_path = Path(__file__).resolve().parents[3] / "scripts/patch_hermes_shared_scope.py"
    spec = importlib.util.spec_from_file_location("portable_hermes_shared_scope", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    backup = plugin_root / ("shared-v2-backup-" + stamp)
    try:
        module.patch_hermes(plugin_root, payload=payload, backup_dir=backup)
    except (RuntimeError, SyntaxError) as error:
        raise ValueError("Unsupported Hermes provider; no files were changed") from error
    print(json.dumps({"hermes_patched": str(plugin_root), "backup": str(backup)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--env-file", type=Path, default=PACKAGE / ".env")
    parser.add_argument("--api-url")
    parser.add_argument("--hermes-plugin-root", type=Path)
    args = parser.parse_args()
    if args.hermes_plugin_root:
        patch_hermes(args.hermes_plugin_root, PACKAGE / "clients/plugins/hermes-plugin-mem0")
    else:
        configure(args.home, args.env_file, args.api_url)
