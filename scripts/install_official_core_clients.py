"""Switch local hosts to upstream native plugins with a self-hosted transport.

Run after source/conformance and candidate API checks. Agent executables and
database contents are never modified by this installer. CLI output is retained
only in the private migration backup; credentials are never command arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from patch_hermes_shared_scope import patch_hermes

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.3"
ZCODE_VERSION = "0.3.3+local.3"


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    path.chmod(0o600)


def runtime_python() -> str:
    candidates = [os.environ.get("MEM0_PYTHON", ""), sys.executable,
                  "/opt/homebrew/bin/python3.12", "/opt/homebrew/bin/python3.13",
                  "/opt/homebrew/bin/python3", "python3.13", "python3.12", "python3.11"]
    for candidate in candidates:
        binary = shutil.which(candidate) if candidate and "/" not in candidate else candidate
        if not binary or not Path(binary).is_file():
            continue
        result = subprocess.run([binary, "-c", "import sys; raise SystemExit(sys.version_info < (3, 10))"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode == 0:
            # Resolving a venv symlink loses that environment's site-packages.
            return str(Path(binary).absolute())
    raise RuntimeError("Python 3.10+ is required; set MEM0_PYTHON to a compatible interpreter")


def pin_interpreter(plugin: Path, python: str) -> int:
    """Only native launch commands vary locally; generated core stays identical."""
    changed = 0
    for relative in ("hooks/hooks.json", ".mcp.json", ".zcode-plugin/plugin.json"):
        path = plugin / relative
        if not path.is_file():
            continue
        data = json.loads(path.read_text())

        def visit(value):
            nonlocal changed
            if isinstance(value, dict):
                command = value.get("command")
                if command == "python3":
                    value["command"] = python
                    changed += 1
                elif isinstance(command, str) and command.startswith("python3 "):
                    value["command"] = shlex.quote(python) + command[len("python3"):]
                    changed += 1
                for item in value.values():
                    visit(item)
            elif isinstance(value, list):
                for item in value:
                    visit(item)

        visit(data)
        write_json(path, data)
    if not changed:
        raise RuntimeError(f"No supported native Python launchers found in {plugin}")
    return changed


@contextmanager
def home_configuration(home: Path):
    """Read the selected home without borrowing another account's identity."""
    values = {"HOME": str(home), "MEM0_SETTINGS_FILE": str(home / ".mem0/settings.json"),
              "MEM0_CONNECTION_FILE": str(home / ".mem0/connection.json")}
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def configure_connection(home: Path) -> None:
    sys.path.insert(0, str(ROOT / "integrations/agent-plugin-core/python"))
    import local_backend

    with home_configuration(home):
        connection = local_backend.connection()
        connection.update(mode="self-hosted", api_url=local_backend.api_url(),
                          api_key=local_backend.api_key(), user_id=local_backend.user_id())
        settings = local_backend.settings()
    write_json(home / ".mem0/connection.json", connection)
    settings.update(mode="self-hosted", api_url=connection["api_url"], user_id=connection["user_id"],
                    scope_policy="shared-v2", default_scope="auto", global_search=False)
    for key in ("auto_save", "auto_search", "native_memory_sync"):
        settings.setdefault(key, True)
    write_json(home / ".mem0/settings.json", settings)


def configure_zcode_marketplace(home: Path) -> None:
    """Keep future ZCode updates on its host adapter, never the Claude entry."""
    directory = home / ".zcode/cli/local-marketplaces/mem0-plugins"
    source = {"source": "directory", "path": str(ROOT / "integrations/zcode-plugin")}
    catalog = {"name": "mem0-plugins", "owner": {"name": "Mem0"},
               "metadata": {"description": "ZCode adapter for the upstream Mem0 core with local HTTP transport"},
               "plugins": [{"name": "mem0", "version": ZCODE_VERSION, "source": source,
                            "description": "ZCode host adapter using the official Mem0 runtime"}]}
    for target in (directory, home / ".zcode/cli/plugins/marketplaces/mem0-plugins"):
        for relative in ("marketplace.json", ".claude-plugin/marketplace.json"):
            write_json(target / relative, catalog)
    path = home / ".zcode/cli/plugins/known_marketplaces.json"
    data = json.loads(path.read_text()) if path.is_file() else {"version": 1, "marketplaces": []}
    selected = [row for row in data["marketplaces"] if row.get("id") == "mem0-plugins"]
    if len(selected) > 1:
        raise RuntimeError("Ambiguous ZCode Mem0 marketplace registrations")
    if not selected:
        data["marketplaces"].append({"id": "mem0-plugins"})
        selected = [data["marketplaces"][-1]]
    selected[0].update(name="mem0-plugins", source={"source": "directory", "path": str(directory)},
                       pluginCount=1, lastUpdated=datetime.now(timezone.utc).isoformat())
    write_json(path, data)


def hermes_python(home: Path, fallback: str) -> str | None:
    candidates = [home / ".hermes/hermes-agent/.venv/bin/python", home / ".hermes/hermes-agent/venv/bin/python",
                  Path(fallback)]
    for candidate in candidates:
        if candidate.is_file() and subprocess.run([str(candidate), "-c", "import httpx"],
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                  timeout=10).returncode == 0:
            return str(candidate.absolute())
    return None


def install(home: Path, backup: Path) -> None:
    os.umask(0o077)
    if not (backup / "manifest.json").is_file():
        raise RuntimeError("A completed private migration backup is required")
    python = runtime_python()
    configure_connection(home)
    logs = backup / "installation-logs"
    logs.mkdir(exist_ok=True)

    def run(name, args):
        result = subprocess.run(args, cwd=ROOT, text=True, capture_output=True,
                                env={**os.environ, "MEM0_TELEMETRY": "false"}, timeout=120)
        (logs / (name + ".stdout")).write_text(result.stdout)
        (logs / (name + ".stderr")).write_text(result.stderr)
        if result.returncode:
            raise RuntimeError(f"{name} failed; inspect private installation logs")
        return json.loads(result.stdout)

    run("codex-remove-old", ["codex", "plugin", "remove", "mem0@mem0-plugins", "--json"])
    run("codex-install", ["codex", "plugin", "add", "mem0@mem0-plugins", "--json"])
    codex_root = home / ".codex/plugins/cache/mem0-plugins/mem0" / VERSION
    if not (codex_root / "core/memory_core.py").is_file():
        raise RuntimeError("Codex did not install the expected official native core")
    pin_interpreter(codex_root, python)

    installed = json.loads((home / ".claude/plugins/installed_plugins.json").read_text()).get("plugins", {})
    for identifier in ("mem0@mem0-self-hosted", "mem0@mem0-plugins"):
        if identifier in installed:
            run("claude-remove-" + identifier.split("@", 1)[1],
                ["claude", "plugin", "uninstall", identifier, "--keep-data", "--scope", "user", "--json"])
    run("claude-install", ["claude", "plugin", "install", "mem0@mem0-plugins", "--scope", "user", "--json",
                           "--config", "mode=self-hosted", "--config", "api_key=", "--config", "search_scope=global"])
    registrations = json.loads((home / ".claude/plugins/installed_plugins.json").read_text())["plugins"]
    claude_root = Path(registrations["mem0@mem0-plugins"][0]["installPath"])
    pin_interpreter(claude_root, python)

    zcode_root = home / ".zcode/cli/plugins/cache/mem0-plugins/mem0" / ZCODE_VERSION
    if zcode_root.exists():
        raise RuntimeError("Refusing to overwrite an existing ZCode migration snapshot")
    shutil.copytree(ROOT / "integrations/zcode-plugin", zcode_root,
                    ignore=shutil.ignore_patterns("__pycache__", "tests", ".pytest_cache", "*.pyc"))
    pin_interpreter(zcode_root, python)
    registry = home / ".zcode/cli/plugins/installed_plugins.json"
    data = json.loads(registry.read_text())
    selected = [item for item in data["plugins"] if item.get("id") == "mem0@mem0-plugins"]
    if len(selected) != 1:
        raise RuntimeError("Expected exactly one ZCode Mem0 registration")
    selected[0].update(version=ZCODE_VERSION, installPath=str(zcode_root),
                       source={"source": "directory", "path": str(ROOT / "integrations/zcode-plugin")},
                       updatedAt=datetime.now(timezone.utc).isoformat())
    write_json(registry, data)
    configure_zcode_marketplace(home)

    patch_hermes(home / ".hermes/hermes-agent/plugins/memory/mem0")
    claw = home / ".openclaw/openclaw.json"
    config = json.loads(claw.read_text())
    cfg = config["plugins"]["entries"]["openclaw-mem0"]["config"]
    cfg.setdefault("skills", {}).setdefault("dream", {})["auto"] = False
    write_json(claw, config)
    report = {"revision": "official-core-20261016", "official_base": "0724291bd864cf807e88ee8981c8226644e8fb42",
              "python": python, "codex": str(codex_root), "claude-code": str(claude_root),
              "zcode": str(zcode_root), "hermes": "official bundled provider plus guarded shared adapter",
              "hermes_path": str(home / ".hermes/hermes-agent/plugins/memory/mem0"),
              "hermes_python": hermes_python(home, python),
              "opencode_path": str(ROOT / "integrations/opencode-plugin"),
              "openclaw_path": str(ROOT / "integrations/openclaw"),
              "openclaw": "official plugin plus HTTP transport; automatic dream disabled"}
    write_json(backup / "official-core-installation.json", report)
    print(json.dumps(report))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args(argv)
    install(args.home, args.backup)


if __name__ == "__main__":
    main()
