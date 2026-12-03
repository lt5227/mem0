"""Restore upgrade backups into separate databases and launch a candidate API."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def prepare(backup, image):
    os.umask(0o077)
    candidate = backup / "candidate"
    candidate.mkdir(exist_ok=False)
    pg_container = "mem0-runtime-postgres-1"
    pg = json.loads(output("docker", "inspect", pg_container))[0]
    pg_env = dict(value.split("=", 1) for value in pg["Config"]["Env"] if "=" in value)
    user = pg_env.get("POSTGRES_USER", "postgres")
    databases = {"postgres": "mem0_scope_v2_canary_20261016", "mem0_app": "mem0_scope_v2_app_canary_20261016"}
    for original, database in databases.items():
        subprocess.run(["docker", "exec", pg_container, "createdb", "-U", user, database], check=True)
        with (backup / f"{original}.dump").open("rb") as source:
            subprocess.run(["docker", "exec", "-i", pg_container, "pg_restore", "-U", user,
                            "--no-owner", "--exit-on-error", "-d", database], stdin=source, check=True)
    psql = ["docker", "exec", pg_container, "psql", "-U", user, "-d", databases["mem0_app"], "-At"]
    raw = output(*psql, "-c", "SELECT value FROM settings WHERE key='config_overrides'")
    if raw:
        config = json.loads(raw)
        vector = config.get("vector_store", {}).get("config")
        if vector:
            if vector.get("connection_string"):
                raise RuntimeError("Canary requires an explicit safe database override for connection_string")
            vector["dbname"] = databases["postgres"]
            escaped = json.dumps(config).replace("'", "''")
            subprocess.run([*psql, "-c", f"UPDATE settings SET value='{escaped}' WHERE key='config_overrides'"],
                           check=True, stdout=subprocess.DEVNULL)
    running = json.loads(output("docker", "inspect", "mem0-runtime-mem0-server-1"))[0]
    env = dict(value.split("=", 1) for value in running["Config"]["Env"] if "=" in value)
    env = {key: value for key, value in env.items() if key.startswith(("APP_", "AUTH_", "JWT_", "POSTGRES_", "MEM0_", "HISTORY_", "DASHBOARD_"))}
    env.update(POSTGRES_DB=databases["postgres"], APP_DB_NAME=databases["mem0_app"],
               HISTORY_DB_PATH="/app/history/history.db", MEM0_TELEMETRY="false")
    env_path = candidate / "api.env"
    env_path.write_text("".join(f"{key}={value}\n" for key, value in env.items()))
    env_path.chmod(0o600)
    shutil.copytree(backup / "history", candidate / "history")
    network = next(iter(running["NetworkSettings"]["Networks"]))
    command = ["docker", "run", "-d", "--name", "mem0-shared-v2-canary", "--network", network,
               "--env-file", str(env_path), "-p", "127.0.0.1:18888:8000", "-v",
               f"{candidate / 'history'}:/app/history", image, "sh", "-c",
               "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port 8000"]
    container = output(*command)
    (candidate / "manifest.json").write_text(json.dumps({"databases": databases, "image": image,
                                                       "container": container, "endpoint": "http://127.0.0.1:18888"}, indent=2))
    print(json.dumps({"candidate": str(candidate), "databases": databases, "container": container}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--image", required=True)
    options = parser.parse_args()
    prepare(options.backup, options.image)
