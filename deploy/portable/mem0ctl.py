#!/usr/bin/env python3
"""Initialize, load and run this portable Mem0 distribution (stdlib only)."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parent


def read_env(path):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, raw = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            raise ValueError("Invalid environment entry; use KEY=value")
        values = shlex.split(raw, comments=True, posix=True)
        result[key] = " ".join(values)
    return result


def architecture(value=None):
    if value and value != "auto":
        if value not in {"arm64", "amd64"}:
            raise ValueError("Supported architectures: arm64, amd64")
        return value
    machine = subprocess.check_output(["docker", "info", "--format", "{{.Architecture}}"], text=True).strip()
    mapped = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(machine)
    if not mapped:
        raise ValueError("Docker daemon architecture is not arm64 or amd64")
    return mapped


def initialize(root=ROOT, arch=None):
    target = root / ".env"
    if target.exists():
        raise ValueError(".env already exists; initialization does not overwrite existing settings")
    text = (root / ".env.example").read_text()
    selected = architecture(arch)
    text = text.replace("MEM0_ARCH=auto", "MEM0_ARCH=" + selected)
    for key in ("POSTGRES_PASSWORD", "ADMIN_API_KEY", "JWT_SECRET"):
        text = text.replace(key + "=GENERATE_ON_FIRST_RUN", key + "=" + secrets.token_hex(32))
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(text)
    print(f"Created .env for linux/{selected}. Fill your LLM/embedding API keys before starting.")


def verify(root=ROOT):
    count = 0
    for line in (root / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ", 1)
        candidate = root / name
        path = candidate.resolve()
        if not path.is_relative_to(root.resolve()) or candidate.is_symlink():
            raise ValueError("Checksum path must stay within the package")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError("Checksum mismatch: " + name)
        count += 1
    print(f"Verified {count} package files")


def settings(root=ROOT):
    env = read_env(root / ".env")
    architecture(env.get("MEM0_ARCH"))
    return env


def validate(env):
    required = ("POSTGRES_PASSWORD", "ADMIN_API_KEY", "JWT_SECRET", "MEM0_DEFAULT_LLM_API_KEY",
                "MEM0_DEFAULT_EMBEDDER_API_KEY")
    missing = [key for key in required if not env.get(key) or env[key].startswith(("GENERATE_", "FILL_"))]
    if missing:
        raise ValueError("Fill these .env fields: " + ", ".join(missing))
    if env.get("POSTGRES_DB") == env.get("APP_DB_NAME"):
        raise ValueError("Vector and application databases must have different names")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", env["POSTGRES_PASSWORD"]):
        raise ValueError("Keep the generated database password, or use URL-safe letters/digits/_/-")


def compose(arguments, root=ROOT):
    env = settings(root)
    # The package's explicit settings win over unrelated shell environment.
    process_env = dict(os.environ)
    process_env.update(env)
    subprocess.run(["docker", "compose", "--project-directory", str(root), "--env-file", str(root / ".env"),
                    "-f", str(root / "docker-compose.yml"), *arguments], check=True, env=process_env)


def load(root=ROOT):
    env = settings(root)
    selected = architecture(env.get("MEM0_ARCH"))
    verify(root)
    archive = root / "images" / f"linux-{selected}.tar"
    if not archive.is_file():
        raise ValueError("Missing architecture image archive: " + archive.name)
    subprocess.run(["docker", "load", "--input", str(archive)], check=True)
    for tag in (f"mem0-portable:official-core-20261016-{selected}", f"mem0-portable-postgres:pg17-{selected}"):
        actual = subprocess.check_output(["docker", "image", "inspect", tag, "--format", "{{.Architecture}}"], text=True).strip()
        if actual != selected:
            raise ValueError("Loaded image architecture does not match the selected platform")


def check(root=ROOT, exercise=False):
    env = settings(root)
    base = "http://127.0.0.1:" + env.get("MEM0_API_PORT", "8888")
    headers = {"Content-Type": "application/json", "X-API-Key": env["ADMIN_API_KEY"]}

    def request(method, path, body=None):
        with urlopen(Request(base + "/v1/shared-memory" + path, headers=headers, method=method,
                             data=json.dumps(body).encode() if body is not None else None), timeout=90) as response:
            return json.loads(response.read())

    try:
        urlopen(base + "/v1/shared-memory/policy", timeout=5).close()
        raise ValueError("Protected API unexpectedly accepted a request without a key")
    except HTTPError as exc:
        if exc.code != 401:
            raise
    policy = request("GET", "/policy")
    if policy.get("version") != "shared-v2":
        raise ValueError("The server does not provide shared-v2")
    result = {"authenticated_policy": True, "unauthenticated_rejected": True, "policy": policy["version"]}
    if exercise:
        from urllib.parse import urlencode

        context = {"user_id": env.get("MEM0_CLIENT_USER_ID", "local-user"), "source_client": "portable-check",
                   "project_id": "portable-check-" + uuid4().hex, "scope": "project", "session_id": uuid4().hex}
        created = []
        try:
            response = request("POST", "/memories", {**context, "infer": False,
                               "messages": [{"role": "user", "content": "Portable Mem0 disposable verification record"}],
                               "metadata": {"type": "portable_probe"}})
            created = [row["id"] for row in response["results"]]
            if not created:
                raise ValueError("Memory creation returned no IDs")
            found = request("POST", "/search", {**context, "query": "Portable Mem0 verification",
                            "top_k": 10, "threshold": 0})
            if not set(created) <= {row["id"] for row in found["results"]}:
                raise ValueError("Created memory was not searchable")
            result["write_search_delete"] = True
        finally:
            for memory_id in created:
                request("DELETE", "/memories/" + memory_id + "?" + urlencode(context))
    print(json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "verify", "load", "up", "check", "status", "logs", "down"])
    parser.add_argument("--arch", choices=["arm64", "amd64"])
    parser.add_argument("--exercise", action="store_true", help="Create/search/delete one probe using your embedding provider")
    args = parser.parse_args()
    if args.action == "init":
        initialize(arch=args.arch)
    elif args.action == "verify":
        verify()
    elif args.action == "load":
        load()
    elif args.action == "up":
        validate(settings())
        compose(["up", "-d", "--wait", "--wait-timeout", "180"])
    elif args.action == "check":
        check(exercise=args.exercise)
    elif args.action == "status":
        compose(["ps"])
    elif args.action == "logs":
        compose(["logs", "--tail", "100", "mem0-server"])
    elif args.action == "down":
        compose(["down"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from exc
