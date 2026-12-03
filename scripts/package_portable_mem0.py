"""Create an allowlisted, data-free Mem0 distribution staging directory."""

import argparse
import hashlib
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def copy_tree(source, destination, *, allowed=None):
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part in {"__pycache__", "node_modules", ".git", ".venv", "venv", ".pytest_cache"} for part in relative.parts):
            continue
        if (path.name.startswith(".env") and path.name != ".env.example") or path.suffix in {
            ".db", ".sqlite", ".sqlite3", ".dump", ".pem", ".key", ".pyc"
        }:
            continue
        if path.is_symlink() or not path.is_file() or (allowed and not allowed(path)):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def stage(destination):
    destination.mkdir(parents=True, exist_ok=False)
    copy_template(destination)
    sdk = destination / "source/sdk"
    sdk.mkdir(parents=True)
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(ROOT / name, sdk / name)
    tracked = set(subprocess.check_output(["git", "ls-files", "mem0"], cwd=ROOT, text=True).splitlines())
    copy_tree(ROOT / "mem0", sdk / "mem0", allowed=lambda path: str(path.relative_to(ROOT)) in tracked)
    server = destination / "source/server"
    server.mkdir(parents=True)
    for path in (ROOT / "server").glob("*.py"):
        shutil.copy2(path, server / path.name)
    for name in ("requirements.txt", "alembic.ini"):
        shutil.copy2(ROOT / "server" / name, server / name)
    for name in ("routers", "alembic"):
        copy_tree(ROOT / "server" / name, server / name,
                  allowed=lambda path: path.suffix in {".py", ".mako", ".ini"})
    plugins = destination / "clients/plugins"
    plugin_versions = {}
    for client in ("codex", "claude-code", "zcode"):
        source = ROOT / "integrations" / (client + "-plugin")
        target = plugins / client
        descriptor = json.loads((source / "plugin-build.json").read_text())
        if not (source / "core/memory_core.py").is_file():
            raise ValueError(f"Build the official generated runtime for {client} before packaging")
        for name in ("core", "skills"):
            copy_tree(source / name, target / name,
                      allowed=lambda path: path.suffix in {".py", ".md", ".json", ".svg"})
        # Native manifests, hooks and adapters are declared by the upstream build
        # target. Copy the generated runtime without patching its identity code.
        for relative in descriptor["native"]["files"]:
            path = source / relative
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Missing native plugin asset: {client}/{relative}")
            destination_file = target / relative
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination_file)
        for name in ("README.md", "plugin-build.json"):
            if (source / name).is_file():
                shutil.copy2(source / name, target / name)
        shutil.copy2(ROOT / "LICENSE", target / "LICENSE")
        plugin_versions[client] = descriptor["version"]
    shutil.copy2(ROOT / "scripts/patch_hermes_shared_scope.py", destination / "clients/patch_hermes_shared_scope.py")
    shutil.copy2(ROOT / "scripts/install_cursor_capture.py", destination / "clients/install_cursor_capture.py")
    for client in ("openclaw", "opencode-plugin"):
        source, target = ROOT / "integrations" / client, plugins / client
        target.mkdir(parents=True)
        for name in ("package.json", "LICENSE", "openclaw.plugin.json", "index.d.ts"):
            if (source / name).is_file():
                shutil.copy2(source / name, target / name)
        for name in ("dist", "skills", "opencode-skills"):
            if (source / name).is_dir():
                copy_tree(source / name, target / name, allowed=lambda path: path.suffix != ".map")
        if client == "opencode-plugin":
            entry = '''import {readFileSync} from "node:fs";
import {homedir} from "node:os";
import {join} from "node:path";
import plugin from "./dist/index.js";
export default async (ctx) => {
  const connection = JSON.parse(readFileSync(process.env.MEM0_CONNECTION_FILE || join(homedir(), ".mem0/connection.json"), "utf8"));
  process.env.MEM0_MODE ||= "self-hosted";
  process.env.MEM0_SCOPE_POLICY ||= "shared-v2";
  process.env.MEM0_API_URL ||= connection.api_url;
  process.env.MEM0_USER_ID ||= connection.user_id;
  process.env.MEM0_API_KEY ||= connection.api_key;
  return plugin(ctx);
};
'''
            (target / "entry.js").write_text(entry)
            package_file = target / "package.json"
            package = json.loads(package_file.read_text())
            package["main"] = "entry.js"
            package["exports"]["."]["import"] = "./entry.js"
            package_file.write_text(json.dumps(package, indent=2) + "\n")
        if not (target / "LICENSE").is_file():
            shutil.copy2(ROOT / "LICENSE", target / "LICENSE")
    copy_tree(ROOT / "integrations/hermes-plugin-mem0", plugins / "hermes-plugin-mem0",
              allowed=lambda path: "tests" not in path.relative_to(ROOT / "integrations/hermes-plugin-mem0").parts
              and (path.suffix in {".py", ".toml", ".md"} or path.name in {"LICENSE", "NOTICE"}))
    shutil.copy2(ROOT / "integrations/agent-plugin-core/python/local_delivery.py",
                 plugins / "hermes-plugin-mem0/_delivery_lock.py")
    shutil.copy2(ROOT / "LICENSE", destination / "LICENSE")
    metadata = {"release": "official-core-20261022-lifecycle", "image_release": "official-core-20261016", "sdk": "2.2.1",
                "official_base_commit": "0724291bd864cf807e88ee8981c8226644e8fb42",
                "python_plugin_core": "0.3.3", "python_plugin_versions": plugin_versions,
                "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "working_tree_snapshot": True, "architectures": ["linux/arm64", "linux/amd64"]}
    (destination / "BUILD-INFO.json").write_text(json.dumps(metadata, indent=2) + "\n")
    checksums(destination)
    print(json.dumps({"staging": str(destination), "files": len(list(destination.rglob("*")))}))


def copy_template(destination):
    source = ROOT / "deploy/portable"
    # Build reports belong to one immutable release, never template refreshes.
    copy_tree(source, destination, allowed=lambda path: path.relative_to(source).parts[:2] != ("docs", "build"))


def verify_image_archives(destination):
    """A rebuilt export may replace its inode while staging still links the old one."""
    inventory = destination / "docs/build/images.json"
    if not inventory.is_file():
        return
    data = json.loads(inventory.read_text())
    for image in data.get("images", []) if isinstance(data, dict) else data:
        path = destination / image.get("archive", f"images/linux-{image['architecture']}.tar")
        tag = image.get("image") or image["tag"]
        with tarfile.open(path) as archive:
            manifest = json.load(archive.extractfile("manifest.json"))
            matches = [row for row in manifest if tag in (row.get("RepoTags") or [])]
            if len(matches) != 1:
                raise ValueError(f"Expected image tag missing or duplicated in {path.name}")
            config = matches[0]["Config"]
            data = archive.extractfile(config).read()
            digest = "sha256:" + hashlib.sha256(data).hexdigest()
            if digest != image["image_id"]:
                raise ValueError(f"Image archive content ID differs from validation: {path.name}")
            if json.loads(data)["architecture"] != image["architecture"]:
                raise ValueError(f"Image archive architecture differs from validation: {path.name}")


def checksums(destination):
    verify_image_archives(destination)
    lines = []
    for path in sorted(destination.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            value = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    value.update(chunk)
            lines.append(value.hexdigest() + "  " + str(path.relative_to(destination)))
    (destination / "SHA256SUMS").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--checksums-only", action="store_true")
    parser.add_argument("--refresh", action="store_true", help="Refresh template assets in an existing staging directory")
    args = parser.parse_args()
    if args.checksums_only:
        checksums(args.destination)
    elif args.refresh:
        copy_template(args.destination)
    else:
        stage(args.destination)
