"""Configure harness identity and disable live telemetry for the test suite."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ["MEM0_TELEMETRY"] = "false"

HOST_ROOT = Path(__file__).resolve().parents[1]
_core = HOST_ROOT / "core"
sys.path.insert(0, str(_core))

import hook_runner  # noqa: E402,F401
import telemetry  # noqa: E402
from memory_core import configure_harness  # noqa: E402

configure_harness("claude-code", data_dir_name="claude-code-plugin", source_tag="claude_code_plugin")
telemetry.init(harness="claude-code", source_tag="CLAUDE_CODE_PLUGIN")


@pytest.fixture(autouse=True)
def isolate_connection_environment(tmp_path, monkeypatch, request):
    """Offline upstream tests never inherit a running local plugin's identity."""
    if "integration" in request.node.path.parts:
        return
    for name in list(os.environ):
        if name.startswith(("MEM0_", "PLUGIN_OPTION_", "CLAUDE_PLUGIN_OPTION_")) or name in {
            "PLUGIN_DATA", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR",
        }:
            monkeypatch.delenv(name)
    home = tmp_path / "isolated-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MEM0_MODE", "platform")
    monkeypatch.setenv("MEM0_SETTINGS_FILE", str(home / "no-settings.json"))
    monkeypatch.setenv("MEM0_CONNECTION_FILE", str(home / "no-connection.json"))
    monkeypatch.setenv("MEM0_CODE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEM0_TELEMETRY", "false")
