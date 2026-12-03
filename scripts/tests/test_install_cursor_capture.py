from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install_cursor_capture import install  # noqa: E402


@pytest.fixture
def cursor_home(tmp_path):
    plugin = tmp_path / ".claude/plugins/cache/mem0-plugins/mem0/0.3.3"
    (plugin / "core").mkdir(parents=True)
    (plugin / "core/hook_runner.py").write_text("# existing official core\n")
    (plugin / ".mcp.json").write_text('{"existing_mcp": true}\n')
    registry = tmp_path / ".claude/plugins/installed_plugins.json"
    registry.write_text(json.dumps({"plugins": {"mem0@mem0-plugins": [
        {"scope": "user", "version": "0.3.3", "installPath": str(plugin)},
    ]}}))
    hooks = tmp_path / ".cursor/hooks.json"
    hooks.parent.mkdir()
    hooks.write_text(json.dumps({"version": 1, "hooks": {
        "stop": [{"command": "existing-stop"}],
        "afterAgentResponse": [{"command": "existing-response"}],
    }}))
    return tmp_path, plugin, hooks


def test_install_preserves_other_hooks_and_mcp_and_is_idempotent(cursor_home):
    home, plugin, hooks = cursor_home
    old_hooks = hooks.read_bytes()
    report = install(home, "/path with spaces/python")
    install(home, "/path with spaces/python")

    value = json.loads(hooks.read_text())
    assert value["hooks"]["stop"] == [{"command": "existing-stop"}]
    responses = value["hooks"]["afterAgentResponse"]
    assert len(responses) == 2
    assert responses[0] == {"command": "existing-response"}
    assert "'/path with spaces/python'" in responses[1]["command"]
    assert "${" not in responses[1]["command"]
    assert (plugin / ".mcp.json").read_text() == '{"existing_mcp": true}\n'
    backup = Path(report["backup"])
    manifest = json.loads((backup / "manifest.json").read_text())
    assert (backup / manifest[str(hooks)]["backup"]).read_bytes() == old_hooks
    assert (plugin / "core/cursor_hooks.py").is_file()


def test_install_refuses_unknown_version_before_changing_configuration(cursor_home):
    home, _, hooks = cursor_home
    registry = home / ".claude/plugins/installed_plugins.json"
    value = json.loads(registry.read_text())
    value["plugins"]["mem0@mem0-plugins"][0]["version"] = "future-version"
    registry.write_text(json.dumps(value))
    before = hooks.read_bytes()
    with pytest.raises(RuntimeError, match="version"):
        install(home, sys.executable)
    assert hooks.read_bytes() == before
