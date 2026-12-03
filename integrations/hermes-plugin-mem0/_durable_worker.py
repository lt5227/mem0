"""Detached local-HTTP outbox sender; imports no Hermes host or model runtime."""

import importlib
import json
import os
import sys
import threading
import types
from pathlib import Path


def main():
    directory = Path(sys.argv[1]).resolve()
    connection = json.loads((directory / ".connection").read_text())
    package = types.ModuleType("hermes_mem0_delivery")
    package.__path__ = [str(Path(__file__).resolve().parent)]
    sys.modules[package.__name__] = package
    backend_module = importlib.import_module(package.__name__ + "._backend")
    durable = importlib.import_module(package.__name__ + "._durable")
    os.environ["MEM0_OUTBOX_DIR"] = str(directory.parent.parent)
    backend = backend_module.SelfHostedBackend(connection["api_key"], connection["host"])
    provider = types.SimpleNamespace(
        _backend=backend,
        _host=connection["host"],
        _api_key=connection["api_key"],
        _user_id=connection["user_id"],
        _agent_id=connection["agent_id"],
        _channel=connection["channel"],
        _sync_lock=threading.Lock(),
        _sync_thread=None,
        _record_success=lambda: None,
        _record_failure=lambda: None,
    )
    try:
        durable.queue(provider, blocking=True)
        provider._sync_thread.join()
    finally:
        backend.close()


if __name__ == "__main__":
    main()
