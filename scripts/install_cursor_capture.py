"""Repair Cursor capture when it imports the installed Claude Code Mem0 plugin.

Keeps the existing MCP server and all memory data. Only two plugin entry files
and Cursor's afterAgentResponse hook change; each previous file is backed up.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLAUDE_SOURCE = ROOT / "integrations/claude-code-plugin"
if not CLAUDE_SOURCE.is_dir():
    CLAUDE_SOURCE = Path(__file__).resolve().parent / "plugins/claude-code"


def install(home: Path, python: str, plugin_id: str = "mem0@mem0-plugins") -> dict:
    registry = json.loads((home / ".claude/plugins/installed_plugins.json").read_text())
    entries = [row for row in registry.get("plugins", {}).get(plugin_id, [])
               if row.get("scope") == "user"]
    if len(entries) != 1:
        raise RuntimeError(f"Expected one user-installed {plugin_id} Claude plugin")
    plugin = Path(entries[0]["installPath"])
    source_version = json.loads((CLAUDE_SOURCE / ".claude-plugin/plugin.json").read_text())["version"]
    if entries[0].get("version") != source_version:
        raise RuntimeError("Installed Claude plugin version differs from the local source; refusing to overwrite")
    if not (plugin / "core/hook_runner.py").is_file():
        raise RuntimeError("The imported plugin is missing its shared runtime")
    hooks_path = home / ".cursor/hooks.json"
    hooks = json.loads(hooks_path.read_text()) if hooks_path.is_file() else {"version": 1, "hooks": {}}
    if hooks.get("version") != 1 or not isinstance(hooks.get("hooks"), dict):
        raise RuntimeError("Unsupported Cursor hooks configuration")
    responses = hooks["hooks"].get("afterAgentResponse", [])
    if not isinstance(responses, list):
        raise RuntimeError("Unsupported afterAgentResponse hooks configuration")
    adapter = plugin / "core/cursor_hooks.py"
    directory = home / ".mem0/cursor-plugin"
    command = (f"MEM0_CODE_DATA_DIR={shlex.quote(str(directory))} "
               f"{shlex.quote(python)} {shlex.quote(str(adapter))} afterAgentResponse")
    owned = str(adapter) + " afterAgentResponse"
    hooks["hooks"]["afterAgentResponse"] = [
        row for row in responses if owned not in str(row.get("command", "")).replace("'", "")
    ] + [{"command": command, "timeout": 3}]
    files = {
        plugin / "adapters/claude/hook.py": (CLAUDE_SOURCE / "adapters/claude/hook.py").read_bytes(),
        adapter: (CLAUDE_SOURCE / "core/cursor_hooks.py").read_bytes(),
        hooks_path: (json.dumps(hooks, ensure_ascii=False, indent=2) + "\n").encode(),
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = home / ".mem0/backups" / ("cursor-capture-" + stamp)
    backup.mkdir(parents=True, mode=0o700)
    previous = {}
    for index, path in enumerate(files):
        previous[path] = path.read_bytes() if path.exists() else None
        if path.exists():
            shutil.copy2(path, backup / str(index))
    manifest = {str(path): {"backup": str(index) if previous[path] is not None else None}
                for index, path in enumerate(files)}
    (backup / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    changed = []
    try:
        for path, content in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
            try:
                temporary.write_bytes(content)
                temporary.chmod(0o600)
                temporary.replace(path)
                changed.append(path)
            finally:
                temporary.unlink(missing_ok=True)
    except Exception:
        for path in changed:
            if previous[path] is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(previous[path])
        raise
    return {"plugin": str(plugin), "cursor_hooks": str(hooks_path), "queue": str(directory),
            "backup": str(backup), "changed_files": len(changed)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--plugin-id", default="mem0@mem0-plugins")
    args = parser.parse_args()
    print(json.dumps(install(args.home, args.python, args.plugin_id), ensure_ascii=False))


if __name__ == "__main__":
    main()
