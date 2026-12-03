"""Keep offline conformance independent of locally installed memory clients."""

import os

import pytest


@pytest.fixture(autouse=True)
def isolate_connection_environment(tmp_path, monkeypatch):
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
