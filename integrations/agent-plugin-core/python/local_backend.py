"""Small HTTP boundary for the self-hosted shared-memory service.

Capture, redaction, batching and retry ownership stay in the upstream core. This
module does not import an SDK, change embeddings, or emulate Platform events.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_client = "coding-agent"
_data_dir_name = "mem0-plugin"


def configure(client: str, data_dir_name: str = "") -> None:
    global _client, _data_dir_name
    _client = client
    _data_dir_name = data_dir_name or f"{client}-plugin"


def settings() -> dict[str, Any]:
    path = Path(os.environ.get("MEM0_SETTINGS_FILE") or Path.home() / ".mem0" / "settings.json")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def connection() -> dict[str, Any]:
    """Host-independent connection file also works when a GUI inherits no shell."""
    path = Path(os.environ.get("MEM0_CONNECTION_FILE") or Path.home() / ".mem0" / "connection.json")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _option(name: str, environment: str = "") -> str:
    return str(
        os.environ.get(f"PLUGIN_OPTION_{name.upper()}")
        or os.environ.get(f"CLAUDE_PLUGIN_OPTION_{name.upper()}")
        or (os.environ.get(environment) if environment else "")
        or ""
    ).strip()


def enabled() -> bool:
    mode = (_option("mode", "MEM0_MODE") or str(connection().get("mode") or settings().get("mode", "platform"))).lower()
    return mode in {"self-hosted", "self_hosted", "local"}


def api_url() -> str:
    value = _option("api_url", "MEM0_API_URL") or str(connection().get("api_url") or connection().get("base_url")
                                                       or settings().get("api_url") or "http://127.0.0.1:8888")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("A valid HTTP(S) self-hosted api_url without embedded credentials is required")
    return value.rstrip("/")


def api_key() -> str:
    """Read legacy literal profile exports for desktop hosts; never source a shell."""
    explicit = (
        os.environ.get("MEM0_API_KEY") or _option("api_key")
        or os.environ.get("CLAUDE_PLUGIN_OPTION_MEM0_API_KEY")
        or connection().get("api_key") or settings().get("api_key") or ""
    )
    if str(explicit).strip():
        return str(explicit).strip()
    pattern = re.compile(r"^\s*(?:export\s+)?MEM0_API_KEY\s*=\s*(.+)$")
    for name in (".zshrc", ".bashrc", ".zprofile", ".bash_profile", ".profile"):
        try:
            lines = (Path.home() / name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            match = pattern.match(line)
            if not match:
                continue
            try:
                parts = shlex.split(match.group(1), comments=True)
            except ValueError:
                continue
            if len(parts) == 1 and parts[0] and not any(char in parts[0] for char in "$`\n\r"):
                return parts[0]
    directory = (os.environ.get("MEM0_CODE_DATA_DIR") or os.environ.get("MEM0_PLUGIN_DATA_DIR")
                 or os.environ.get("PLUGIN_DATA") or os.environ.get("CLAUDE_PLUGIN_DATA"))
    cache = Path(directory).expanduser() if directory else Path.home() / ".mem0" / _data_dir_name
    try:
        return (cache / "api-key").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def user_id() -> str:
    return str(
        _option("user_id", "MEM0_CODE_USER_ID") or os.environ.get("MEM0_USER_ID")
        or os.environ.get("MEM0_RESOLVED_USER_ID") or connection().get("user_id") or settings().get("user_id")
        or os.environ.get("USER") or os.environ.get("USERNAME") or "default"
    ).strip()


def context(project_id: str | None, session_id: str | None = None, *, scope: str = "auto") -> dict[str, Any]:
    value: dict[str, Any] = {"user_id": user_id(), "source_client": _client, "scope": scope}
    if not value["user_id"] or "*" in value["user_id"]:
        raise ValueError("A non-wildcard user_id is required for the self-hosted service")
    if project_id:
        value["project_id"] = project_id
    if session_id:
        value["session_id"] = session_id
    return value


def request(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    query: dict[str, Any] | None = None,
    timeout: float = 15,
) -> tuple[dict[str, Any] | list[Any], int, int]:
    """Call the versioned local route; return the same size tuple as the core."""
    if not path.startswith("/") or ".." in path or "?" in path or "#" in path:
        raise ValueError("A local shared-memory route path is required")
    url = api_url() + "/v1/shared-memory" + path
    if query:
        url += "?" + urllib.parse.urlencode({key: value for key, value in query.items() if value is not None})
    raw = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    headers = {"Content-Type": "application/json",
               "X-Mem0-Source": "MEM0_PLUGIN", "X-Mem0-Client": "mem0-plugin/local-http"}
    key = api_key()
    if key:
        headers["X-API-Key"] = key
    # The same host allowlist as generated _harness_id.py; unknown hosts omit it.
    if _client in {"claude-code", "codex", "cursor", "kimi", "antigravity"}:
        headers["X-Application"] = _client
    wire = urllib.request.Request(url, data=raw, headers=headers, method=method)
    with urllib.request.urlopen(wire, timeout=timeout) as response:
        response_raw = response.read()
    return json.loads(response_raw or b"{}"), len(raw or b""), len(response_raw)


def acknowledged_count(response: Any) -> int:
    """A completed synchronous add is a result list, including an empty one."""
    if not isinstance(response, dict) or not isinstance(response.get("results"), list):
        raise ValueError("Self-hosted add did not return a completed results list")
    if response.get("status") in {"FAILED", "PENDING", "QUEUED"} or response.get("error"):
        raise ValueError("Self-hosted add was not completed")
    return len(response["results"])


# Public spellings for installers/diagnostics; both use the same transport.
get_settings = settings
local_api_request = request
