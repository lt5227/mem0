"""Regression tests for additive Claude Code native-memory mirroring."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import URLError

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def test_claude_hooks_allow_native_write_and_mirror_after_success():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())

    pretool_commands = json.dumps(hooks["hooks"]["PreToolUse"])
    assert "block_memory_write.sh" not in pretool_commands

    posttool = hooks["hooks"]["PostToolUse"]
    mirror = next(item for item in posttool if item.get("matcher") == "Write|Edit|MultiEdit")
    assert "native_memory_sync.py" in mirror["hooks"][0]["command"]

    session_start = (PLUGIN_ROOT / "scripts" / "on_session_start.sh").read_text()
    assert "do not also call" in session_start
    assert "add_memory" in session_start


def test_native_memory_path_recognizes_index_and_topic_files(tmp_path):
    from native_memory_sync import native_memory_name

    root = tmp_path / ".claude" / "projects" / "-workspace-app" / "memory"

    assert native_memory_name(root / "MEMORY.md") == "memory/MEMORY.md"
    assert native_memory_name(root / "respond-in-chinese.md") == "memory/respond-in-chinese.md"
    assert native_memory_name(tmp_path / "MEMORY.md") is None
    assert native_memory_name(root / "notes.txt") is None


def test_relative_hook_path_uses_request_workspace(tmp_path):
    from native_memory_sync import path_from_hook

    payload = {"cwd": str(tmp_path), "tool_input": {"file_path": ".claude/memory/MEMORY.md"}}

    path, cwd = path_from_hook(payload)

    assert path == tmp_path / ".claude" / "memory" / "MEMORY.md"
    assert cwd == str(tmp_path)


def test_chunking_preserves_short_and_long_memory_content():
    from native_memory_sync import chunk_content

    short = "Respond in Chinese"
    long = "x" * 17_000

    assert chunk_content(short) == [short]
    assert "".join(chunk_content(long)) == long
    assert chunk_content("") == []


def test_native_sync_is_independent_from_general_auto_save(monkeypatch):
    import native_memory_sync

    monkeypatch.delenv("MEM0_NATIVE_MEMORY_SYNC", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_NATIVE_MEMORY_SYNC", raising=False)
    monkeypatch.setattr(
        native_memory_sync,
        "resolve_config",
        lambda: {"auto_save": False, "native_memory_sync": True},
    )

    assert native_memory_sync._native_sync_enabled()


def test_complete_revision_requires_every_chunk():
    from native_memory_sync import _is_complete

    records = [
        {"metadata": {"content_hash": "abc", "chunk_count": 2, "chunk_index": 1}},
        {"metadata": {"content_hash": "abc", "chunk_count": 2, "chunk_index": 2}},
    ]

    assert _is_complete(records, "abc", 2)
    assert not _is_complete(records[:1], "abc", 2)


def test_post_chunk_uses_project_scope_and_native_metadata(monkeypatch):
    from native_memory_sync import post_chunk

    captured = {}

    def mock_urlopen(request, timeout=None):
        captured.update(json.loads(request.data.decode("utf-8")))
        response = MagicMock(status=200)
        response.read.return_value = b'{"status":"SUCCEEDED"}'
        response.__enter__ = lambda value: value
        response.__exit__ = MagicMock(return_value=False)
        return response

    monkeypatch.setenv("MEM0_MODE", "platform")
    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        assert post_chunk(
            "test-key",
            "Always respond in Chinese.",
            user_id="alice",
            project_id="isug",
            branch="main",
            filename="memory/respond-in-chinese.md",
            content_hash="abc",
            chunk_index=1,
            chunk_count=1,
        )

    assert captured["app_id"] == "isug"
    assert captured["user_id"] == "alice"
    assert captured["metadata"]["source"] == "claude-native-memory"
    assert captured["metadata"]["file"] == "memory/respond-in-chinese.md"
    assert captured["infer"] is False


def test_non_memory_write_hook_is_a_quiet_noop(tmp_path):
    script = PLUGIN_ROOT / "scripts" / "native_memory_sync.py"
    payload = {"cwd": str(tmp_path), "tool_input": {"file_path": str(tmp_path / "README.md")}}

    result = subprocess.run(
        ["python3", str(script)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout == ""


def test_sync_adds_replacement_before_deleting_stale_revision(tmp_path, monkeypatch):
    from native_memory_sync import sync_file

    memory_file = tmp_path / ".claude" / "projects" / "-workspace" / "memory" / "MEMORY.md"
    memory_file.parent.mkdir(parents=True)
    memory_file.write_text("Always respond in Chinese.")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    operations = []

    def response(body: bytes, status: int = 200):
        value = MagicMock(status=status)
        value.read.return_value = body
        value.__enter__ = lambda item: item
        value.__exit__ = MagicMock(return_value=False)
        return value

    def mock_urlopen(request, timeout=None):
        operations.append(request.get_method())
        if len(operations) == 1:
            existing = {
                "results": [
                    {
                        "id": "old-memory",
                        "metadata": {"source": "claude-native-memory", "file": "memory/MEMORY.md"},
                    }
                ]
            }
            return response(json.dumps(existing).encode())
        if request.get_method() == "POST":
            return response(b'{"status":"SUCCEEDED"}')
        return response(b"")

    monkeypatch.setenv("MEM0_MODE", "platform")
    monkeypatch.setenv("MEM0_API_KEY", "test-key")
    monkeypatch.setenv("MEM0_PROJECT_ID", "isug")
    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        assert sync_file(memory_file, str(workspace))

    assert operations == ["POST", "POST", "DELETE"]


def test_sync_failure_keeps_stale_revision(tmp_path, monkeypatch):
    from native_memory_sync import sync_file

    memory_file = tmp_path / ".claude" / "projects" / "-workspace" / "memory" / "MEMORY.md"
    memory_file.parent.mkdir(parents=True)
    memory_file.write_text("Always respond in Chinese.")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    operations = []

    def response(body: bytes):
        value = MagicMock(status=200)
        value.read.return_value = body
        value.__enter__ = lambda item: item
        value.__exit__ = MagicMock(return_value=False)
        return value

    def mock_urlopen(request, timeout=None):
        operations.append(request.get_method())
        if len(operations) == 1:
            existing = {
                "results": [
                    {
                        "id": "old-memory",
                        "metadata": {"source": "claude-native-memory", "file": "memory/MEMORY.md"},
                    }
                ]
            }
            return response(json.dumps(existing).encode())
        raise URLError("backend unavailable")

    monkeypatch.setenv("MEM0_MODE", "platform")
    monkeypatch.setenv("MEM0_API_KEY", "test-key")
    monkeypatch.setenv("MEM0_PROJECT_ID", "isug")
    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        assert not sync_file(memory_file, str(workspace))

    assert operations == ["POST", "POST"]
