#!/usr/bin/env python3
"""Mirror Claude Code native memory Markdown files into mem0.

The Claude Code PostToolUse hook invokes this script after a successful
Write/Edit/MultiEdit call. Native file writes always remain authoritative:
all sync failures are reported and converted to a successful exit status.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _backend import (
    adapt_add_payload,
    adapt_search_payload,
    auth_headers,
    endpoint,
    is_configured,
    normalize_response,
    resolve_api_url,
)
from _identity import resolve_api_key, resolve_config, resolve_user_id
from _project import resolve_branch, resolve_project_id
from _sensitive import protect_payload

MAX_FILE_SIZE = 200_000
MAX_CHUNK_CHARS = 8_000
SOURCE = "claude-native-memory"

# Native memory roots, keyed by the home-directory marker that identifies the
# client. ZCode stores its auto-memory at
# ~/.zcode/cli/memories/projects/<slug>-<hash>/memory/, a structural clone of
# Claude Code's ~/.claude/projects/<key>/memory/ -- same MEMORY.md index plus
# topic files, loaded into context the same way.
NATIVE_ROOTS = {".claude": "claude", ".zcode": "zcode"}
NATIVE_LABELS = {"claude": "Claude", "zcode": "ZCode"}


def native_source(client: str) -> str:
    """Per-client metadata.source.

    Both clients name their index file memory/MEMORY.md, and mirrors are
    de-duplicated on (source, file). Sharing one source would make each
    client's sync delete the other's mirror on every write, so the client is
    part of the key. "claude" keeps the original literal to stay compatible
    with mirrors written before ZCode support existed.
    """
    return SOURCE if client == "claude" else f"{client}-native-memory"


def native_memory_client(path: Path) -> str | None:
    """Return the client owning a native memory path, or None if it is not one."""
    try:
        resolved = path.expanduser().resolve(strict=False)
    except OSError:
        return None
    for marker, client in NATIVE_ROOTS.items():
        if marker in resolved.parts:
            return client
    return None


def native_memory_name(path: Path) -> str | None:
    """Return a stable memory-relative name for native memory Markdown."""
    try:
        resolved = path.expanduser().resolve(strict=False)
    except OSError:
        return None
    if resolved.suffix.lower() != ".md":
        return None

    parts = resolved.parts
    for marker in NATIVE_ROOTS:
        try:
            root_index = parts.index(marker)
            # "memories" never matches: index() compares whole path segments.
            memory_index = parts.index("memory", root_index + 1)
        except ValueError:
            continue
        if memory_index >= len(parts) - 1:
            return None
        return "/".join(parts[memory_index:])
    return None


def zcode_project_key(cwd: str) -> str:
    """Reproduce ZCode's native-memory project key.

    From the shipped bundle (resolveProjectMemoryDir):

        r = path.resolve(workspacePath)
        o = workspaceIdentity || (win32 ? r.toLowerCase() : r)
        n = sha256(o).hex.slice(0, 16)
        i = workspaceIdentity ? "project" : slug(basename(r) || "project")
        -> join(cliStorageRoot, "memories", "projects", `${i}-${n}`, "memory")

    where slug lowercases, collapses every run outside [a-z0-9._-] to "-",
    trims leading/trailing "-", and truncates to 48 characters. Verified
    against all three project keys present in a live ~/.zcode install.
    """
    resolved = os.path.abspath(os.path.expanduser(cwd))
    digest_source = resolved.lower() if sys.platform == "win32" else resolved
    digest = hashlib.sha256(digest_source.encode("utf-8")).hexdigest()[:16]
    slug = re.sub(r"[^a-z0-9._-]+", "-", os.path.basename(resolved).lower())
    slug = re.sub(r"^-+|-+$", "", slug)[:48] or "project"
    return f"{slug}-{digest}"


def native_memory_dir(cwd: str, client: str) -> Path | None:
    """Directory holding a client's native memory Markdown for one workspace."""
    if client == "zcode":
        return Path.home() / ".zcode" / "cli" / "memories" / "projects" / zcode_project_key(cwd) / "memory"
    if client == "claude":
        key = os.path.abspath(os.path.expanduser(cwd)).replace("/", "-")
        return Path.home() / ".claude" / "projects" / key / "memory"
    return None


def chunk_content(content: str) -> list[str]:
    """Preserve all native-memory content while keeping API payloads bounded."""
    content = content.strip()
    if not content:
        return []
    return [content[offset : offset + MAX_CHUNK_CHARS] for offset in range(0, len(content), MAX_CHUNK_CHARS)]


def _response_json(response: Any) -> Any:
    raw = response.read()
    if not raw:
        return {}
    return normalize_response(json.loads(raw))


def wait_for_event(api_key: str, result: Any, *, attempts: int = 8) -> bool:
    """Wait briefly for an asynchronous Platform write before replacing old data."""
    if not isinstance(result, dict):
        return True
    status = str(result.get("status") or "").upper()
    if status in {"SUCCEEDED", "SUCCESS", "COMPLETED"}:
        return True
    if status in {"FAILED", "ERROR", "CANCELLED"}:
        return False
    event_id = result.get("event_id")
    if not event_id:
        return True

    url = f"{resolve_api_url()}/v1/event/{quote(str(event_id), safe='')}/"
    for attempt in range(attempts):
        if attempt:
            time.sleep(0.5)
        request = urllib.request.Request(url, headers=auth_headers(api_key, json_content=False), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                event = _response_json(response)
        except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
            continue
        status = str(event.get("status") or "").upper() if isinstance(event, dict) else ""
        if status in {"SUCCEEDED", "SUCCESS", "COMPLETED"}:
            return True
        if status in {"FAILED", "ERROR", "CANCELLED"}:
            return False
    return False


def find_existing(
    api_key: str, user_id: str, project_id: str, filename: str, source: str = SOURCE
) -> list[dict[str, Any]] | None:
    """Find prior mirrors for one native file; return None when search fails."""
    payload = adapt_search_payload(
        {
            "query": f"native memory {filename}",
            "filters": {
                "AND": [
                    {"user_id": user_id},
                    {"app_id": project_id},
                    {"metadata": {"source": source}},
                    {"metadata": {"file": filename}},
                ]
            },
            "top_k": 100,
            "threshold": 0.0,
        }
    )
    request = urllib.request.Request(
        endpoint("search"),
        data=json.dumps(payload).encode("utf-8"),
        headers=auth_headers(api_key),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = _response_json(response)
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError) as exc:
        print(f"[mem0-native-sync] search failed for {filename}: {exc}", file=sys.stderr)
        return None

    results = data if isinstance(data, list) else data.get("results", [])
    return [
        item
        for item in results
        if isinstance(item, dict)
        and item.get("metadata", {}).get("source") == source
        and item.get("metadata", {}).get("file") == filename
    ]


def _is_complete(records: list[dict[str, Any]], content_hash: str, chunk_count: int) -> bool:
    indexes = {
        item.get("metadata", {}).get("chunk_index")
        for item in records
        if item.get("metadata", {}).get("content_hash") == content_hash
        and item.get("metadata", {}).get("chunk_count") == chunk_count
    }
    return indexes == set(range(1, chunk_count + 1))


def post_chunk(
    api_key: str,
    content: str,
    *,
    user_id: str,
    project_id: str,
    branch: str,
    filename: str,
    content_hash: str,
    chunk_index: int,
    chunk_count: int,
    client: str = "claude",
) -> bool:
    metadata: dict[str, Any] = {
        "type": "native_memory",
        "source": native_source(client),
        "file": filename,
        "content_hash": content_hash,
        "chunk_index": chunk_index,
        "chunk_count": chunk_count,
    }
    if branch and branch != "unknown":
        metadata["branch"] = branch
    payload = {
        "messages": [
            {
                "role": "user",
                "content": (
                    f"## {NATIVE_LABELS.get(client, client.title())} Native Memory: {filename}"
                    f"\n\nProject: {project_id}\n\n{content}"
                ),
            }
        ],
        "user_id": user_id,
        "app_id": project_id,
        "metadata": metadata,
        "infer": False,
    }
    try:
        payload = adapt_add_payload(protect_payload(payload))
    except ValueError as exc:
        print(f"[mem0-native-sync] skipped sensitive content in {filename}: {exc}", file=sys.stderr)
        return False

    request = urllib.request.Request(
        endpoint("add"),
        data=json.dumps(payload).encode("utf-8"),
        headers=auth_headers(api_key),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status not in (200, 201, 202):
                return False
            return wait_for_event(api_key, _response_json(response))
    except (OSError, urllib.error.URLError) as exc:
        print(f"[mem0-native-sync] add failed for {filename}: {exc}", file=sys.stderr)
        return False


def delete_records(api_key: str, records: list[dict[str, Any]]) -> None:
    for item in records:
        memory_id = item.get("id")
        if not memory_id:
            continue
        request = urllib.request.Request(
            endpoint("delete", str(memory_id)),
            headers=auth_headers(api_key, json_content=False),
            method="DELETE",
        )
        try:
            with urllib.request.urlopen(request, timeout=10):
                pass
        except (OSError, urllib.error.URLError) as exc:
            print(f"[mem0-native-sync] stale memory cleanup failed for {memory_id}: {exc}", file=sys.stderr)


def sync_file(path: Path, cwd: str) -> bool:
    filename = native_memory_name(path)
    client = native_memory_client(path)
    if filename is None or client is None or not path.is_file():
        return False
    try:
        if path.stat().st_size > MAX_FILE_SIZE:
            print(f"[mem0-native-sync] skipped oversized file: {filename}", file=sys.stderr)
            return False
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"[mem0-native-sync] cannot read {filename}: {exc}", file=sys.stderr)
        return False

    api_key = resolve_api_key()
    if not is_configured(api_key):
        return False
    user_id = resolve_user_id()
    project_id = resolve_project_id(cwd)
    branch = resolve_branch(cwd)
    records = find_existing(api_key, user_id, project_id, filename, native_source(client))
    if records is None:
        return False

    chunks = chunk_content(content)
    if not chunks:
        delete_records(api_key, records)
        return True

    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if _is_complete(records, content_hash, len(chunks)):
        return True

    for index, chunk in enumerate(chunks, start=1):
        if not post_chunk(
            api_key,
            chunk,
            user_id=user_id,
            project_id=project_id,
            branch=branch,
            filename=filename,
            content_hash=content_hash,
            chunk_index=index,
            chunk_count=len(chunks),
            client=client,
        ):
            return False

    # Add the complete replacement before deleting the previous revision, so
    # a transient write failure never destroys the last known-good mirror.
    delete_records(api_key, records)
    return True


def _native_sync_enabled() -> bool:
    explicit = os.environ.get("MEM0_NATIVE_MEMORY_SYNC") or os.environ.get("CLAUDE_PLUGIN_OPTION_NATIVE_MEMORY_SYNC")
    if explicit is not None:
        return explicit.strip().lower() not in {"0", "false", "no", "off"}
    return bool(resolve_config().get("native_memory_sync", True))


def path_from_hook(payload: dict[str, Any]) -> tuple[Path | None, str]:
    cwd = str(payload.get("cwd") or os.getcwd())
    tool_input = payload.get("tool_input") or {}
    raw_path = tool_input.get("file_path") or tool_input.get("path")
    if not raw_path:
        return None, cwd
    path = Path(str(raw_path)).expanduser()
    if not path.is_absolute():
        path = Path(cwd) / path
    return path, cwd


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scan", type=Path, help="Sync every Markdown file under a native memory directory")
    parser.add_argument("--cwd", default="", help="Workspace used to resolve the mem0 project scope")
    parser.add_argument("--print-dir", metavar="CWD", help="Print the native memory directory for --client and exit")
    parser.add_argument("--client", default="claude", choices=sorted(NATIVE_ROOTS.values()))
    args = parser.parse_args()

    # --print-dir is a pure path query used by the session-start hook to decide
    # whether a native memory store exists; it must answer even when syncing
    # is switched off.
    if args.print_dir:
        directory = native_memory_dir(args.print_dir, args.client)
        if directory is not None:
            print(directory)
        return 0

    if not _native_sync_enabled():
        return 0
    try:
        if args.scan:
            cwd = args.cwd or os.environ.get("MEM0_CWD") or os.getcwd()
            if args.scan.is_dir():
                for path in sorted(args.scan.rglob("*.md")):
                    sync_file(path, cwd)
            return 0

        payload = json.load(sys.stdin)
        path, cwd = path_from_hook(payload)
        if path is not None:
            sync_file(path, cwd)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[mem0-native-sync] non-blocking sync error: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
