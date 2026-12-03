"""Portable packaging safety and recipient configuration regression checks."""

import hashlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ctl = load_module("mem0ctl", ROOT / "deploy/portable/mem0ctl.py")
clients = load_module("portable_clients", ROOT / "deploy/portable/clients/configure.py")
packager = load_module("portable_packager", ROOT / "scripts/package_portable_mem0.py")


def test_image_content_id_must_match_the_validated_export(tmp_path):
    image = "mem0-portable:official-core-20261016-arm64"
    config = json.dumps({"architecture": "arm64", "os": "linux"}).encode()
    digest = hashlib.sha256(config).hexdigest()
    config_path = "blobs/sha256/" + digest
    archive = tmp_path / "images/linux-arm64.tar"
    archive.parent.mkdir()
    with tarfile.open(archive, "w") as target:
        for name, data in [(config_path, config), ("manifest.json", json.dumps([
            {"Config": config_path, "RepoTags": [image], "Layers": []}]).encode())]:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            target.addfile(member, io.BytesIO(data))
    inventory = tmp_path / "docs/build/images.json"
    inventory.parent.mkdir(parents=True)
    values = {"images": [{"tag": image, "architecture": "arm64", "image_id": "sha256:" + "0" * 64}]}
    inventory.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="content ID"):
        packager.checksums(tmp_path)
    values["images"][0]["image_id"] = "sha256:" + digest
    inventory.write_text(json.dumps(values))
    packager.checksums(tmp_path)
    assert (tmp_path / "SHA256SUMS").is_file()


def test_template_refresh_preserves_release_specific_reports(tmp_path, monkeypatch):
    template = tmp_path / "source/deploy/portable"
    (template / "docs/build").mkdir(parents=True)
    (template / "docs/build/images.json").write_text("obsolete build report")
    (template / "README.md").write_text("current instructions")
    target = tmp_path / "release"
    (target / "docs/build").mkdir(parents=True)
    report = target / "docs/build/images.json"
    report.write_text("verified current release")
    monkeypatch.setattr(packager, "ROOT", tmp_path / "source")
    packager.copy_template(target)
    assert report.read_text() == "verified current release"
    assert (target / "README.md").read_text() == "current instructions"


def test_copy_never_carries_runtime_credentials_or_data(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    for name in (".env", ".env.backup", "history.db", "memory.sqlite3", "private.pem", ".env.example", "module.py"):
        (source / name).write_text("fixture")
    packager.copy_tree(source, target)
    assert sorted(path.name for path in target.iterdir()) == [".env.example", "module.py"]


def test_initialization_is_unique_private_and_non_overwriting(tmp_path):
    (tmp_path / ".env.example").write_text((ROOT / "deploy/portable/.env.example").read_text())
    ctl.initialize(tmp_path, "amd64")
    config = ctl.read_env(tmp_path / ".env")
    secrets = [config[key] for key in ("POSTGRES_PASSWORD", "ADMIN_API_KEY", "JWT_SECRET")]
    assert len(set(secrets)) == 3
    assert all(len(value) == 64 for value in secrets)
    assert config["MEM0_ARCH"] == "amd64"
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600
    original = (tmp_path / ".env").read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        ctl.initialize(tmp_path, "arm64")
    assert (tmp_path / ".env").read_bytes() == original


def test_environment_is_parsed_without_shell_execution(tmp_path):
    path = tmp_path / ".env"
    path.write_text('API_KEY="literal$()#value"\nEMPTY=\nNAME=value # comment\n')
    assert ctl.read_env(path) == {"API_KEY": "literal$()#value", "EMPTY": "", "NAME": "value"}
    path.write_text("invalid-command\n")
    with pytest.raises(ValueError):
        ctl.read_env(path)


def test_checksum_rejects_tampering_and_escape(tmp_path):
    (tmp_path / "asset").write_text("safe")
    packager.checksums(tmp_path)
    ctl.verify(tmp_path)
    (tmp_path / "asset").write_text("changed")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        ctl.verify(tmp_path)
    (tmp_path / "SHA256SUMS").write_text("0" * 64 + "  ../outside\n")
    with pytest.raises(ValueError, match="within"):
        ctl.verify(tmp_path)


def test_checksum_rejects_symlink(tmp_path):
    (tmp_path / "asset").write_text("safe")
    (tmp_path / "link").symlink_to(tmp_path / "asset")
    digest = hashlib.sha256(b"safe").hexdigest()
    (tmp_path / "SHA256SUMS").write_text(digest + "  link\n")
    with pytest.raises(ValueError, match="within"):
        ctl.verify(tmp_path)


def test_recipient_configuration_preserves_host_files_and_hides_key(tmp_path, monkeypatch, capsys):
    package = tmp_path / "bundle"
    for name in ("codex", "claude-code", "zcode", "openclaw", "opencode-plugin"):
        directory = package / "clients/plugins" / name
        directory.mkdir(parents=True)
        (directory / "asset").write_text("plugin")
        if name in {"codex", "claude-code", "zcode"}:
            manifest_dir = directory / {"codex": ".codex-plugin", "claude-code": ".claude-plugin",
                                        "zcode": ".zcode-plugin"}[name]
            manifest_dir.mkdir()
            (manifest_dir / "plugin.json").write_text(json.dumps({"name": "mem0", "version": "0.3.3-test"}))
            (directory / "core").mkdir()
            (directory / "core/mcp_server.py").write_text("# official core fixture\n")
    recipient = tmp_path / "recipient"
    (recipient / ".mem0").mkdir(parents=True)
    (recipient / ".mem0/settings.json").write_text('{"custom_setting":"keep-me"}')
    legacy = recipient / ".mem0/portable-shared-v2/plugins/codex/scripts"
    legacy.mkdir(parents=True)
    (legacy / "run_mcp_server.sh").write_text("# old managed entry\n")
    host = recipient / ".claude/settings.json"
    host.parent.mkdir()
    host.write_text('{"enabledPlugins":{"other":true}}')
    env = package / ".env"
    env.write_text("ADMIN_API_KEY=recipient-generated-test-key\nMEM0_CLIENT_USER_ID=receiver\nMEM0_API_PORT=18888\n")
    monkeypatch.setattr(clients, "PACKAGE", package)
    target = clients.configure(recipient, env)
    assert host.read_text() == '{"enabledPlugins":{"other":true}}'
    settings = json.loads((recipient / ".mem0/settings.json").read_text())
    assert settings["custom_setting"] == "keep-me"
    assert settings["mode"] == "self-hosted"
    connection = recipient / ".mem0/connection.json"
    assert stat.S_IMODE(connection.stat().st_mode) == 0o600
    assert json.loads(connection.read_text())["api_key"] == "recipient-generated-test-key"
    assert list((recipient / ".mem0").glob("settings.json.backup-*"))
    assert "recipient-generated-test-key" not in capsys.readouterr().out
    for name in ("codex", "claude-code", "zcode"):
        content = (target / "generated" / (name + "-mcp.json")).read_text()
        assert "recipient-generated-test-key" not in content
        server = json.loads(content)["mcpServers"]["mem0"]
        assert server["command"] == "python3"
        assert Path(server["args"][0]).name == "mcp_server.py"
        assert Path(server["args"][0]).parent.name == "core"
        host_root = {"codex": "PLUGIN_ROOT", "claude-code": "CLAUDE_PLUGIN_ROOT", "zcode": "ZCODE_PLUGIN_ROOT"}[name]
        assert Path(server["env"][host_root]) == Path(server["args"][0]).parents[1]
        assert server["env"]["MEM0_CONNECTION_FILE"] == str(connection)
        catalog = json.loads((target / (name + "-marketplace/.claude-plugin/marketplace.json")).read_text())
        assert catalog["plugins"][0]["version"] == "0.3.3-test"
    assert not (target / "plugins/codex/scripts/run_mcp_server.sh").exists()
    assert list(target.glob("backups/*/plugins/codex/scripts/run_mcp_server.sh"))
    config = json.loads((target / "generated/openclaw.json").read_text())
    assert config["plugins"]["entries"]["openclaw-mem0"]["config"]["skills"]["dream"]["auto"] is False


def test_staged_python_clients_use_generated_official_core(tmp_path):
    destination = tmp_path / "distribution"
    packager.stage(destination)
    metadata = json.loads((destination / "BUILD-INFO.json").read_text())
    assert metadata["release"] == "official-core-20261022-lifecycle"
    assert metadata["image_release"] == "official-core-20261016"
    assert metadata["official_base_commit"] == "0724291bd864cf807e88ee8981c8226644e8fb42"
    for client in ("codex", "claude-code", "zcode"):
        plugin = destination / "clients/plugins" / client
        source = ROOT / "integrations" / (client + "-plugin")
        for filename in ("memory_core.py", "mcp_server.py", "hook_runner.py", "local_backend.py", "native_memory.py"):
            assert (plugin / "core" / filename).read_bytes() == (source / "core" / filename).read_bytes()
        assert not (plugin / "scripts").exists()
        assert not (plugin / "requirements.txt").exists()
        assert (plugin / "hooks/hooks.json").is_file()
        assert (plugin / "skills/search/SKILL.md").is_file()
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        result = subprocess.run(
            [sys.executable, str(plugin / "core/mcp_server.py")],
            input="\n".join(json.dumps(value) for value in messages) + "\n",
            text=True, capture_output=True, check=True, timeout=15,
            env={**os.environ, "MEM0_MODE": "self-hosted", "MEM0_TELEMETRY": "false",
                 "MEM0_CODE_DATA_DIR": str(tmp_path / "client-data" / client),
                 "MEM0_SETTINGS_FILE": str(tmp_path / "missing-settings.json"),
                 "MEM0_CONNECTION_FILE": str(tmp_path / "missing-connection.json")},
        )
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        tools = next(value["result"]["tools"] for value in responses if value.get("id") == 2)
        assert [tool["name"] for tool in tools] == ["search_memories"]
        assert "project_id" in tools[0]["inputSchema"]["properties"]
    assert (destination / "clients/patch_hermes_shared_scope.py").read_bytes() == (
        ROOT / "scripts/patch_hermes_shared_scope.py"
    ).read_bytes()


def test_keyless_configuration_requires_explicit_auth_disabled_and_preserves_switches(tmp_path, monkeypatch):
    package = tmp_path / "bundle"
    packager.stage(package)
    monkeypatch.setattr(clients, "PACKAGE", package)
    recipient = tmp_path / "recipient"
    env = package / ".env"
    env.write_text("ADMIN_API_KEY=\nMEM0_CLIENT_USER_ID=receiver\n")
    with pytest.raises(ValueError, match="Initialize"):
        clients.configure(recipient, env)
    assert not recipient.exists()
    (recipient / ".mem0").mkdir(parents=True)
    switches = {"auto_save": False, "auto_search": False, "native_memory_sync": False}
    (recipient / ".mem0/settings.json").write_text(json.dumps(switches))
    env.write_text("AUTH_DISABLED=true\nADMIN_API_KEY=\nMEM0_CLIENT_USER_ID=receiver\n")
    target = clients.configure(recipient, env)
    assert json.loads((recipient / ".mem0/connection.json").read_text())["api_key"] == ""
    settings = json.loads((recipient / ".mem0/settings.json").read_text())
    assert all(settings[name] is value for name, value in switches.items())
    stale = target / "codex-marketplace/plugins/mem0/scripts/legacy.sh"
    stale.parent.mkdir()
    stale.write_text("# old managed runtime\n")
    clients.configure(recipient, env)
    assert not stale.exists()
    assert list(target.glob("backups/*/codex-marketplace/mem0/scripts/legacy.sh"))


def test_unsupported_hermes_is_rejected_before_any_write(tmp_path):
    (tmp_path / "_backend.py").write_text("class Unsupported: pass\n")
    (tmp_path / "__init__.py").write_text("# unknown host version\n")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    with pytest.raises(ValueError, match="Unsupported"):
        clients.patch_hermes(tmp_path, tmp_path)
    assert before == {path.name: path.read_bytes() for path in tmp_path.iterdir()}


def test_hermes_patch_is_backed_up_and_idempotent(tmp_path):
    plugin, payload = tmp_path / "plugin", tmp_path / "payload"
    plugin.mkdir()
    payload.mkdir()
    (plugin / "_backend.py").write_text("class SelfHostedBackend:\n    def _json(self, method, path, **kwargs):\n"
                                         "        resp = self._client.request(method, path, **kwargs)\n")
    (plugin / "__init__.py").write_text("class Provider:\n    def initialize(self, session_id, **kwargs):\n"
                                         "        self._backend = self._create_backend()\n"
                                         '    def sync_turn(self, user_content: str, assistant_content: str, *, session_id: str = "") -> None:\n'
                                         "        pass\n"
                                         "    def _shutdown_backend(self):\n"
                                         "        pass\n"
                                         "    def handle_tool_call(self, tool_name: str, args: dict, **kwargs) -> str:\n"
                                         "        return 'result'\n"
                                         "    def _start_prefetch(self, query):\n"
                                         "        backend = self._backend\n"
                                         "        def _run():\n"
                                         "            results = backend.search(\n"
                                         "                query, filters=self._read_filters(), top_k=10, rerank=False,\n"
                                         "            )\n"
                                         "        _run()\n")
    (payload / "_shared_scope.py").write_text("# bundled adapter\n")
    (payload / "_durable.py").write_text("# durable delivery adapter\n")
    (payload / "_durable_worker.py").write_text("# detached local HTTP worker\n")
    (payload / "_delivery_lock.py").write_text("# cross-process lock\n")
    clients.patch_hermes(plugin, payload)
    first = (plugin / "__init__.py").read_text()
    assert "automatic_search_call(backend.search," in first
    clients.patch_hermes(plugin, payload)
    assert (plugin / "__init__.py").read_text() == first
    assert len(list(plugin.glob("shared-v2-backup-*"))) == 2
