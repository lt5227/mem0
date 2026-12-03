"""Optional local Markdown mirror; delivery uses the upstream handoff worker.

Native files remain authoritative. A failed replacement keeps its old mirror,
and the worker retries its durable handoff on a later session start.
"""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import local_backend
from memory_core import data_dir, redact, touch_handoff_heartbeat

MAX_FILE_BYTES = 200_000
CHUNK_CHARS = 8_000
MAX_PROJECT_ROWS = 10_000
NATIVE_ROOTS = {
    "claude": (".claude", "projects"),
    "zcode": (".zcode", "cli", "memories", "projects"),
}


def _enabled() -> bool:
    value = (os.environ.get("MEM0_NATIVE_MEMORY_SYNC")
             or os.environ.get("CLAUDE_PLUGIN_OPTION_NATIVE_MEMORY_SYNC"))
    if value is None:
        value = local_backend.settings().get("native_memory_sync", True)
    return local_backend.enabled() and str(value).lower() not in {"0", "false", "no", "off"}


def _native_file(path: Path, client: str) -> tuple[Path, str] | None:
    root_parts = NATIVE_ROOTS.get(client)
    if root_parts is None:
        return None
    resolved = path.expanduser().resolve()
    root = Path.home().joinpath(*root_parts).resolve()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        return None
    parts = relative.parts
    if len(parts) < 3 or parts[1] != "memory" or resolved.suffix.lower() != ".md":
        return None
    return resolved, "/".join(parts[1:])


def prepare_job(payload: dict, client: str) -> dict | None:
    """Select successful native writes without persisting tool text or responses."""
    if not _enabled() or payload.get("tool_name") not in {"Write", "Edit", "MultiEdit"}:
        return None
    response = payload.get("tool_response") or {}
    if isinstance(response, dict) and (
        response.get("isError") or response.get("is_error") or response.get("error")
        or response.get("success") is False or response.get("exit_code", 0) != 0
    ):
        return None
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return None
    raw_path = tool_input.get("file_path") or tool_input.get("path")
    if not raw_path:
        return None
    cwd = str(payload.get("cwd") or os.getcwd())
    path = Path(str(raw_path)).expanduser()
    if not path.is_absolute():
        path = Path(cwd) / path
    selected = _native_file(path, client)
    if not selected or not selected[0].is_file():
        return None
    return {"cwd": cwd, "session_id": str(payload.get("session_id") or "unknown-session"),
            "native_memory_file": str(selected[0]), "native_memory_client": client}


@contextmanager
def _file_lock(project: str, source: str, filename: str):
    """Serialize same-file mirror jobs across sessions without locking evidence."""
    material = "\0".join((local_backend.user_id(), project, source, filename))
    directory = data_dir() / "native-memory-locks"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (hashlib.sha256(material.encode()).hexdigest() + ".lock")
    try:
        # A killed worker may leave a lock. Ordinary HTTP calls time out well
        # before this lease, so recovery does not steal an active replacement.
        if path.exists():
            snapshot = path.stat()
            if time.time() - snapshot.st_mtime > 900:
                token = path.read_text(encoding="ascii")
                # An owner may have renewed or replaced the observed file
                # while we inspected it. Never reclaim that newer lease.
                if (_owns_lock(path, snapshot.st_dev, snapshot.st_ino, token)
                        and time.time() - path.stat().st_mtime > 900):
                    path.unlink()
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as error:
        raise OSError("Another native-memory mirror is still active") from error
    identity = os.fstat(descriptor)
    token = uuid.uuid4().hex
    lease = (path, descriptor, identity.st_dev, identity.st_ino, token)
    try:
        os.write(descriptor, token.encode("ascii"))
        yield lease
    finally:
        try:
            if _owns_lock(path, identity.st_dev, identity.st_ino, token):
                path.unlink(missing_ok=True)
        finally:
            os.close(descriptor)


def _owns_lock(path: Path, device: int, inode: int, token: str) -> bool:
    try:
        current = path.stat()
        return ((current.st_dev, current.st_ino) == (device, inode)
                and path.read_text(encoding="ascii") == token)
    except (OSError, UnicodeError):
        return False


def _renew_lock(lease) -> None:
    if lease is None:
        return
    path, descriptor, device, inode, token = lease
    if not _owns_lock(path, device, inode, token):
        raise OSError("Native-memory lock ownership changed; retry the durable handoff")
    # Touch the held descriptor, so a replaced path cannot renew another
    # worker's lock between the ownership check and this syscall.
    if os.utime in os.supports_fd:
        os.utime(descriptor)
    else:
        os.utime(path)


def _records(context: dict, source: str, filename: str, lease) -> list[dict]:
    result, _, _ = _request("GET", "/memories", query={**context, "top_k": MAX_PROJECT_ROWS}, _lease=lease)
    rows = result.get("results") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Native-memory inventory was not a completed results list")
    if len(rows) >= MAX_PROJECT_ROWS:
        raise ValueError("Native-memory inventory limit reached; old mirrors were preserved")
    return [row for row in rows if isinstance(row, dict)
            and (row.get("metadata") or {}).get("source") == source
            and (row.get("metadata") or {}).get("file") == filename]


def _request(*args, _lease=None, **kwargs):
    """Keep the upstream recovery lease fresh across multi-chunk replacements."""
    touch_handoff_heartbeat()
    _renew_lock(_lease)
    try:
        return local_backend.request(*args, **kwargs)
    finally:
        touch_handoff_heartbeat()
        _renew_lock(_lease)


def _matching_chunks(rows: list[dict], digest: str, count: int) -> set[int]:
    return {(row.get("metadata") or {}).get("chunk_index") for row in rows
            if (row.get("metadata") or {}).get("content_hash") == digest
            and (row.get("metadata") or {}).get("chunk_count") == count}


def sync_job(store, payload: dict) -> dict:
    """Replace one project/client/file only after its new chunks are confirmed."""
    if not _enabled():
        return {"status": "native-memory-succeeded", "reason": "disabled"}
    client = str(payload.get("native_memory_client") or "")
    selected = _native_file(Path(str(payload.get("native_memory_file") or "")), client)
    if not selected or not selected[0].is_file():
        return {"status": "native-memory-succeeded", "reason": "file-unavailable"}
    path, filename = selected
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Native-memory file exceeds the mirror size limit; old mirror was preserved")
    content = path.read_text(encoding="utf-8")
    digest = hashlib.sha256(content.encode()).hexdigest()
    # Reuse upstream redaction; native Markdown never bypasses credential guards.
    protected = redact(content).strip()
    chunks = [protected[index:index + CHUNK_CHARS] for index in range(0, len(protected), CHUNK_CHARS)]
    session_id = str(payload.get("session_id") or "unknown-session")
    repo = store.repo_for_session(session_id, payload.get("cwd"))
    source = "claude-native-memory" if client == "claude" else "zcode-native-memory"
    context = local_backend.context(repo.app_id, session_id, scope="project")
    with _file_lock(repo.app_id, source, filename) as lease:
        old = _records(context, source, filename, lease)
        present = _matching_chunks(old, digest, len(chunks))
        for index, chunk in enumerate(chunks, start=1):
            if index in present:
                continue
            metadata = {"type": "native_memory", "source": source, "file": filename,
                        "content_hash": digest, "chunk_index": index, "chunk_count": len(chunks)}
            if repo.branch and repo.branch != "unknown":
                metadata["branch"] = repo.branch
            result, _, _ = _request("POST", "/memories", {
                **context, "infer": False, "metadata": metadata,
                "messages": [{"role": "user", "content": (
                    f"## {'Claude' if client == 'claude' else 'ZCode'} Native Memory: {filename}"
                    f"\n\nProject: {repo.app_id}\n\n{chunk}"
                )}],
            }, _lease=lease)
            if not isinstance(result, dict) or not isinstance(result.get("results"), list) or not any(
                isinstance(row, dict) and row.get("id") for row in result["results"]
            ):
                raise ValueError("Native-memory write was not acknowledged; old mirror was preserved")
        confirmed = _records(context, source, filename, lease)
        if _matching_chunks(confirmed, digest, len(chunks)) != set(range(1, len(chunks) + 1)):
            raise ValueError("Native-memory replacement is incomplete; old mirror was preserved")
        for row in old:
            metadata = row.get("metadata") or {}
            if (metadata.get("content_hash"), metadata.get("chunk_count")) == (digest, len(chunks)):
                continue
            if row.get("id"):
                _request("DELETE", "/memories/" + quote(str(row["id"]), safe=""), query=context, _lease=lease)
    return {"status": "native-memory-succeeded", "chunk_count": len(chunks)}
