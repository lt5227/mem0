"""Migration helpers must retain identity, switches and future host sources."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def installer(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    for name in list(os.environ):
        if name.startswith(("MEM0_", "CLAUDE_PLUGIN_OPTION_", "PLUGIN_OPTION_")):
            monkeypatch.delenv(name)
    spec = importlib.util.spec_from_file_location("official_installer_under_test", ROOT / "scripts/install_official_core_clients.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def test_keyless_home_keeps_existing_identity_and_automatic_switches(installer, tmp_path, monkeypatch):
    target = tmp_path / "target"
    other = tmp_path / "other"
    _write(target / ".mem0/settings.json", {"mode": "self-hosted", "api_url": "http://127.0.0.1:9999",
                                          "user_id": "target-user", "auto_save": False, "auto_search": False,
                                          "native_memory_sync": False})
    _write(other / ".mem0/connection.json", {"mode": "self-hosted", "api_url": "http://127.0.0.1:8888",
                                           "user_id": "other-user", "api_key": "other-fixture-key"})
    monkeypatch.setenv("HOME", str(other))
    installer.configure_connection(target)
    connection = json.loads((target / ".mem0/connection.json").read_text())
    settings = json.loads((target / ".mem0/settings.json").read_text())
    assert connection["user_id"] == "target-user"
    assert connection["api_url"] == "http://127.0.0.1:9999"
    assert not connection.get("api_key")
    assert all(settings[key] is False for key in ("auto_save", "auto_search", "native_memory_sync"))
    assert os.environ["HOME"] == str(other)


def test_zcode_future_updates_resolve_the_thin_host_instead_of_claude(installer, tmp_path):
    known = tmp_path / ".zcode/cli/plugins/known_marketplaces.json"
    _write(known, {"version": 1, "marketplaces": [
        {"id": "mem0-plugins", "source": {"source": "directory", "path": str(ROOT)}},
        {"id": "unrelated", "source": {"source": "github", "repo": "example/unrelated"}},
    ]})
    installer.configure_zcode_marketplace(tmp_path)
    data = json.loads(known.read_text())
    selected = next(row for row in data["marketplaces"] if row["id"] == "mem0-plugins")
    assert selected["source"]["path"] != str(ROOT)
    catalog = json.loads((Path(selected["source"]["path"]) / "marketplace.json").read_text())
    assert catalog["plugins"][0]["source"] == {
        "source": "directory", "path": str(ROOT / "integrations/zcode-plugin")}
    assert data["marketplaces"][1] == {"id": "unrelated", "source": {"source": "github", "repo": "example/unrelated"}}
    for relative in ("marketplace.json", ".claude-plugin/marketplace.json"):
        cache = tmp_path / ".zcode/cli/plugins/marketplaces/mem0-plugins" / relative
        assert json.loads(cache.read_text()) == catalog


def test_native_python_pinning_preserves_venv_executable_path(installer, tmp_path, monkeypatch):
    executable = tmp_path / "venv/bin/python"
    executable.parent.mkdir(parents=True)
    executable.symlink_to(sys.executable)
    monkeypatch.setenv("MEM0_PYTHON", str(executable))
    assert installer.runtime_python() == str(executable)


def test_legacy_installer_is_only_a_forwarder(installer):
    spec = importlib.util.spec_from_file_location("retired_installer_under_test", ROOT / "scripts/install_local_shared_scope_clients.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main.__module__ == "install_official_core_clients"
    source = Path(module.__file__).read_text()
    assert "integrations/mem0-plugin" not in source
