"""Regression tests for hook-input cwd project resolution."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
HOOK = PLUGIN_ROOT / "scripts" / "enforce_metadata_defaults.sh"


def run_hook(payload: dict, home: Path, **env_overrides: str) -> dict:
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "MEM0_USER_ID": "alice",
        **env_overrides,
    }
    result = subprocess.run(
        ["bash", str(HOOK)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=PLUGIN_ROOT,
        env=env,
        check=True,
    )
    return json.loads(result.stdout)


def test_hook_uses_request_cwd_instead_of_plugin_cwd(tmp_path):
    workspace = tmp_path / "actual-workspace"
    workspace.mkdir()
    payload = {
        "cwd": str(workspace),
        "tool_name": "mcp__mem0__add_memory",
        "tool_input": {"text": "remember this"},
    }

    output = run_hook(payload, tmp_path)
    updated = output["hookSpecificOutput"]["updatedInput"]

    assert updated["user_id"] == "alice"
    assert updated["app_id"] == "actual-workspace"
    assert updated["app_id"] != PLUGIN_ROOT.name


def test_hook_request_cwd_honors_project_map(tmp_path):
    workspace = tmp_path / "multi-root-workspace"
    workspace.mkdir()
    mem0_dir = tmp_path / ".mem0"
    mem0_dir.mkdir()
    (mem0_dir / "project_map.json").write_text(json.dumps({str(workspace): "shared-project"}))
    payload = {
        "cwd": str(workspace),
        "tool_name": "mcp__mem0__search_memories",
        "tool_input": {"query": "architecture"},
    }

    output = run_hook(payload, tmp_path)
    filters = output["hookSpecificOutput"]["updatedInput"]["filters"]

    assert {"app_id": "shared-project"} in filters["AND"]


def test_explicit_project_id_overrides_hook_request_cwd(tmp_path):
    workspace = tmp_path / "actual-workspace"
    workspace.mkdir()
    payload = {
        "cwd": str(workspace),
        "tool_name": "mcp__mem0__add_memory",
        "tool_input": {"text": "remember this"},
    }

    output = run_hook(payload, tmp_path, MEM0_PROJECT_ID="explicit-project")
    updated = output["hookSpecificOutput"]["updatedInput"]

    assert updated["app_id"] == "explicit-project"
