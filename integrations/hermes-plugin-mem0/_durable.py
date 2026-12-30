"""Durable local-HTTP turn delivery for the official Hermes memory provider."""

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from ._delivery_lock import delivery_lock, retry_delay
from ._shared_scope import settings, tool_context


def queue(provider, user_content=None, assistant_content=None, session_id="", *, blocking=False):
    backend = provider._backend
    if backend is None or not provider._host:
        return False
    namespace = hashlib.sha256(f"{provider._host}:{provider._user_id}".encode()).hexdigest()[:16]
    directory = Path(os.environ.get("MEM0_OUTBOX_DIR", str(Path.home() / ".mem0/outbox"))) / "hermes" / namespace
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = {
        "host": provider._host,
        "api_key": getattr(provider, "_api_key", ""),
        "user_id": provider._user_id,
        "agent_id": provider._agent_id,
        "channel": provider._channel,
    }
    temporary_connection = directory / (".connection-" + uuid.uuid4().hex)
    temporary_connection.write_text(json.dumps(connection))
    temporary_connection.chmod(0o600)
    temporary_connection.replace(directory / ".connection")
    provider._durable_directory = directory
    if user_content is not None:
        provider._durable_detached = False
        value = {
            "messages": [
                {"role": "user", "content": user_content},
                {"role": "assistant", "content": assistant_content or ""},
            ],
            "user_id": provider._user_id,
            "agent_id": provider._agent_id,
            "infer": True,
            "metadata": {"channel": provider._channel, "type": "task_learning", "session_id": session_id},
            "context": {"project_id": getattr(backend, "_scope_project_id", None), "session_id": session_id},
        }
        digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        temporary = directory / (digest + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                os.chmod(handle.name, 0o600)
                json.dump({"value": value, "done": False, "attempts": 0, "due": 0}, handle)
            os.link(temporary, directory / (digest + ".json"))
        except FileExistsError:
            pass
        finally:
            temporary.unlink(missing_ok=True)

    def deliver():
        with delivery_lock(directory, blocking=blocking) as acquired:
            if not acquired:
                return
            while True:
                if settings().get("auto_save") is False:
                    return
                remaining = False
                for path in directory.glob("*.json"):
                    try:
                        job = json.loads(path.read_text())
                    except (OSError, ValueError):
                        remaining = True
                        continue
                    if job["done"]:
                        continue
                    remaining = True
                    if job["due"] > time.time():
                        continue
                    try:
                        value = dict(job["value"])
                        context = value.pop("context")
                        messages = value.pop("messages")
                        with tool_context(context):
                            backend.add(messages, **value)
                        job = {"done": True, "attempts": job["attempts"]}
                        provider._record_success()
                    except Exception:
                        job["attempts"] += 1
                        job["due"] = time.time() + retry_delay(job["attempts"])
                        provider._record_failure()
                    temporary = path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(job))
                    temporary.chmod(0o600)
                    temporary.replace(path)
                    if getattr(backend, "_client", None) is not None and backend._client.is_closed:
                        return  # Release ownership to the detached worker's fresh HTTP client.
                if not remaining:
                    return
                time.sleep(2)

    with provider._sync_lock:
        if not provider._sync_thread or not provider._sync_thread.is_alive():
            provider._sync_thread = threading.Thread(target=deliver, daemon=True, name="mem0-durable-sync")
            provider._sync_thread.start()
    return True


def detach(provider):
    """Continue queued local turns after the official provider shuts down."""
    directory = getattr(provider, "_durable_directory", None)
    if directory is None or getattr(provider, "_durable_detached", False):
        return
    pending = False
    for path in directory.glob("*.json"):
        try:
            pending |= not json.loads(path.read_text()).get("done", False)
        except (OSError, ValueError):
            pending = True
    if not pending:
        return
    with (directory / "worker.log").open("a") as log:
        os.chmod(log.name, 0o600)
        subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("_durable_worker.py")), str(directory)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            close_fds=True,
            **(
                {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt"
                else {"start_new_session": True}
            ),
        )
    provider._durable_detached = True
