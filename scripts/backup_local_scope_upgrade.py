"""Back up the existing local deployment before the shared-scope upgrade.

Only logical PostgreSQL dumps and SQLite's online backup API are used. Secrets
stay in owner-only backup files and are never printed in the command journal.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def backup(destination, runtime, home):
    os.umask(0o077)
    destination.mkdir(parents=True, exist_ok=False)
    manifests = {"created_at": datetime.now(timezone.utc).isoformat(), "files": {}, "commands": []}
    pg_container = "mem0-runtime-postgres-1"
    pg = json.loads(subprocess.check_output(["docker", "inspect", pg_container], text=True))[0]
    env = dict(item.split("=", 1) for item in pg["Config"]["Env"] if "=" in item)
    pg_user = env.get("POSTGRES_USER", "postgres")

    for database in ("postgres", "mem0_app"):
        target = destination / f"{database}.dump"
        command = ["docker", "exec", pg_container, "pg_dump", "-U", pg_user, "-d", database, "-Fc"]
        with target.open("wb") as output:
            run(*command, stdout=output)
        run("docker", "exec", "-i", pg_container, "pg_restore", "--list", stdin=target.open("rb"),
            stdout=subprocess.DEVNULL)
        manifests["commands"].append(command)

    fingerprint_sql = (
        "SELECT id::text, encode(sha256(convert_to(payload::text, 'UTF8')), 'hex'), "
        "encode(sha256(convert_to(vector::text, 'UTF8')), 'hex') "
        "FROM public.memories_qwen37_1024 ORDER BY id"
    )
    command = ["docker", "exec", pg_container, "psql", "-U", pg_user, "-d", "postgres", "-At",
               "-F", "\t", "-c", fingerprint_sql]
    rows = subprocess.check_output(command, text=True).splitlines()
    fingerprints = [{"id": row[0], "payload_sha256": row[1], "vector_sha256": row[2]}
                    for row in (line.split("\t") for line in rows)]
    (destination / "memory-fingerprints.json").write_text(json.dumps(fingerprints, indent=2) + "\n")
    manifests["memory_count"] = len(fingerprints)
    manifests["commands"].append(command)

    # All SQLite files receive a consistent snapshot while the service runs.
    for source in sorted((runtime / "history").rglob("*.db")):
        target = destination / "history" / source.relative_to(runtime / "history")
        target.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as original:
            with sqlite3.connect(target) as copied:
                original.backup(copied)
                assert copied.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    configuration_files = [
        runtime / "docker-compose.yml", runtime / ".env", runtime / "init-db.sh",
        home / ".mem0/settings.json", home / ".mem0/project_map.json", home / ".mem0/connection.json",
        home / ".codex/config.toml", home / ".claude/settings.json",
        home / ".claude/plugins/installed_plugins.json", home / ".claude/plugins/known_marketplaces.json",
        home / ".zcode/cli/config.json", home / ".zcode/cli/plugins/installed_plugins.json",
        home / ".zcode/cli/plugins/known_marketplaces.json", home / ".config/opencode/opencode.json",
        home / ".openclaw/openclaw.json", home / ".hermes/config.yaml", home / ".hermes/mem0.json",
        home / ".hermes/.env",
    ]
    configuration_files.extend((home / ".hermes/profiles").glob("*/mem0.json"))
    configuration_files.extend((home / ".hermes/profiles").glob("*/config.yaml"))
    configuration_files.extend((home / ".hermes/profiles").glob("*/.env"))
    for source in configuration_files:
        if source.is_file():
            target = destination / "configuration" / source.relative_to(home)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            target.chmod(0o600)

    plugin_roots = [
        home / ".claude/local-marketplaces/mem0-self-hosted",
        home / ".hermes/hermes-agent/plugins/memory/mem0",
        home / "Workspace/opensource/mem0/integrations/openclaw/dist",
    ]
    for directory in (".codex", ".claude", ".zcode/cli"):
        cache = home / directory / "plugins/cache/mem0-plugins/mem0"
        if cache.is_dir():
            plugin_roots.extend(path for path in cache.iterdir() if path.is_dir())
    for source in plugin_roots:
        if source.is_dir():
            target = destination / "plugins" / source.relative_to(home)
            shutil.copytree(source, target, symlinks=True,
                            ignore=shutil.ignore_patterns("node_modules", "venv", "__pycache__", ".DS_Store"))

    server = json.loads(subprocess.check_output(["docker", "inspect", "mem0-runtime-mem0-server-1"],
                                               text=True))[0]
    manifests["previous_image_id"] = server["Image"]
    manifests["previous_image_tag"] = server["Config"]["Image"]
    manifests["repository_head"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    for path in sorted(destination.rglob("*")):
        if path.is_file() and not path.is_symlink():
            path.chmod(0o600)
            manifests["files"][str(path.relative_to(destination))] = {
                "size": path.stat().st_size, "sha256": digest(path),
            }
    (destination / "manifest.json").write_text(json.dumps(manifests, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"backup": str(destination), "memory_count": len(fingerprints),
                      "files": len(manifests["files"]), "previous_image_id": server["Image"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, default=Path("/Users/lilei/DevComponent/mem0"))
    parser.add_argument("--home", type=Path, default=Path.home())
    options = parser.parse_args()
    backup(options.destination, options.runtime, options.home)
