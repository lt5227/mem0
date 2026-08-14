"""Regression tests for editor-specific MCP runtime configuration."""

from __future__ import annotations

import json
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def test_claude_mcp_uses_plain_plugin_root_placeholder():
    config = json.loads((PLUGIN_ROOT / ".mcp.json").read_text())
    server = config["mcpServers"]["mem0"]

    assert server["command"] == "bash"
    assert server["args"] == ["${CLAUDE_PLUGIN_ROOT}/scripts/run_mcp_server.sh"]
    assert "${CLAUDE_PLUGIN_ROOT:-" not in json.dumps(config)


def test_codex_uses_relative_inline_mcp_config():
    manifest = json.loads((PLUGIN_ROOT / ".codex-plugin" / "plugin.json").read_text())
    compatibility_config = json.loads((PLUGIN_ROOT / ".codex-mcp.json").read_text())
    server = manifest["mcpServers"]["mem0"]

    assert server["command"] == "./scripts/run_mcp_server.sh"
    # This cwd only locates the bundled launcher. Project identity comes from
    # request-scoped MCP roots, never from the plugin cache directory.
    assert server["cwd"] == "."
    assert manifest["mcpServers"] == compatibility_config["mcpServers"]

    gateway = (PLUGIN_ROOT / "scripts" / "mcp_server.py").read_text()
    assert "ctx.session.list_roots()" in gateway


def test_dependency_installer_enforces_runtime_requirements():
    script = (PLUGIN_ROOT / "scripts" / "ensure_deps.sh").read_text()

    assert "sys.version_info >= (3, 10)" in script
    assert "import httpx, mcp, mem0" in script
    assert "-m venv --clear" in script
    assert "MEM0_PYTHON" in script
