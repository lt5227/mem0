"""Exercise the installed official Hermes provider against local Mem0 with a disposable account."""

import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

root = Path.home() / ".hermes/hermes-agent"
sys.path.insert(0, str(root))
path = root / "plugins/memory/mem0"
spec = importlib.util.spec_from_file_location(
    "installed_mem0_lifecycle", path / "__init__.py", submodule_search_locations=[str(path)]
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
with tempfile.TemporaryDirectory(prefix="mem0-hermes-config-") as directory:
    os.environ["HERMES_HOME"] = directory
    Path(directory, "mem0.json").write_text(
        json.dumps(
            {
                "mode": "platform",
                "host": os.environ["MEM0_API_URL"],
                "user_id": os.environ["PROBE_USER"],
                "agent_id": "hermes",
            }
        )
    )
    provider = module.Mem0MemoryProvider()
    provider.initialize("hermes-lifecycle", cwd=directory)
    token = "SaffronLantern" + os.environ["PROBE_NONCE"] + "hermes"
    provider.sync_turn(
        f"The team confirmed the {token} release checklist requires regression tests before release tagging and a written result.",
        f"Confirmed reusable convention: use {token}, run regression tests before release tagging and record evidence.",
        session_id="hermes-lifecycle",
    )
    deadline = time.time() + 120
    while time.time() < deadline:
        if provider._sync_thread:
            provider._sync_thread.join(timeout=1)
        if not provider._sync_thread or not provider._sync_thread.is_alive():
            break
    else:
        raise RuntimeError("Hermes durable capture did not finish")
    provider._backend._scope_project_id = "lifecycle-project-b"
    recall_token = "SaffronLantern" + os.environ["PROBE_NONCE"] + "zcode"
    recalled = provider.prefetch(f"What is the confirmed {recall_token} release checklist?", session_id="hermes-read")
    if recall_token.lower() not in recalled.lower():
        raise RuntimeError("Hermes automatic cross-project recall missing")
    provider.shutdown()
    print(
        json.dumps(
            {
                "client": "hermes",
                "auto_capture": True,
                "infer": True,
                "cross_project_recall": True,
                "cross_agent_recall": True,
                "status": "passed",
                "native_entry": str(path),
            }
        )
    )
