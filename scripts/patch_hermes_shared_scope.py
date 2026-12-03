"""Install the shared HTTP adapter without replacing Hermes's bundled provider.

Known provider shapes are validated before writing any file. A changed upstream
prefetch implementation must fail installation instead of silently losing the
automatic-recall gate.
"""

import ast
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SCOPE_DESCRIPTION = (
    "Local shared-v2: auto recalls this user across projects and agents, including legacy; "
    "write confirmed cross-project preferences as personal, repository knowledge as project, "
    "owner drafts as private, temporary state as session; global and legacy are explicit read-only searches."
)


def replace_once(source, before, after, label):
    if source.count(before) != 1:
        raise RuntimeError(f"Unsupported Hermes {label}; expected one installation anchor")
    return source.replace(before, after, 1)


def patch_prefetch(source):
    tree = ast.parse(source)
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_start_prefetch"]
    if len(functions) != 1:
        raise RuntimeError("Unsupported Hermes prefetch method")
    function = functions[0]
    calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
    wrapped = [node for node in calls if isinstance(node.func, ast.Name)
               and node.func.id in {"automatic_search", "automatic_search_call"}]
    searches = [node for node in calls if isinstance(node.func, ast.Attribute)
                and node.func.attr in {"search", "_search"}]
    if len(wrapped) == 1 and not searches:
        return source
    if len(searches) != 1 or wrapped:
        raise RuntimeError("Unsupported Hermes prefetch search implementation")
    call = searches[0]
    # The two supported hosts call backend.search(...) or self._search(...).
    target = ast.get_source_segment(source, call.func)
    if target not in {"backend.search", "self._search"}:
        raise RuntimeError("Unsupported Hermes prefetch search target")
    lines = source.splitlines(keepends=True)
    start = sum(len(line) for line in lines[:call.func.lineno - 1]) + call.func.col_offset
    end = sum(len(line) for line in lines[:call.func.end_lineno - 1]) + call.func.end_col_offset
    # Keep upstream arguments, error handling, timeout and threading unchanged.
    source = source[:start] + "automatic_search_call(" + target + "," + source[end + 1:]
    lines = source.splitlines(keepends=True)
    insert_at = function.body[0].lineno - 1
    if isinstance(function.body[0], ast.Expr) and isinstance(function.body[0].value, ast.Constant):
        insert_at = function.body[0].end_lineno
    indent = " " * (function.col_offset + 4)
    lines.insert(insert_at, indent + "from ._shared_scope import automatic_search_call\n")
    updated = "".join(lines)
    ast.parse(updated)
    return updated


def patch_hermes(path, payload=None, backup_dir=None):
    path = Path(path)
    payload = Path(payload) if payload is not None else ROOT / "integrations/hermes-plugin-mem0"
    backend_path, entry_path = path / "_backend.py", path / "__init__.py"
    backend = backend_path.read_text()
    entry = patch_prefetch(entry_path.read_text())
    if "from ._durable import detach" not in entry:
        anchor = "    def _shutdown_backend(self):"
        entry = replace_once(entry, anchor, anchor + "\n        from ._durable import detach\n"
                             "        detach(self)\n", "durable shutdown")
    if "from ._durable import queue" not in entry:
        anchor = '    def sync_turn(self, user_content: str, assistant_content: str, *, session_id: str = "") -> None:'
        entry = replace_once(entry, anchor, anchor + '\n        from ._durable import queue\n'
                             '        if queue(self, user_content, assistant_content, session_id):\n'
                             '            return\n', "durable turn capture")
        anchor = "        self._backend = self._create_backend()"
        entry = replace_once(entry, anchor, anchor + '\n        from ._durable import queue\n'
                             '        queue(self)\n', "durable startup recovery")
    if "from ._shared_scope import adapt_request" not in backend:
        anchor = "        resp = self._client.request(method, path, **kwargs)"
        backend = replace_once(backend, anchor,
                               "        from ._shared_scope import adapt_request\n"
                               "        path, kwargs = adapt_request(self, method, path, kwargs)\n" + anchor,
                               "HTTP backend")
    if "def _shared_handle_tool_call" not in entry:
        anchor = "    def handle_tool_call(self, tool_name: str, args: dict, **kwargs) -> str:"
        entry = replace_once(entry, anchor, anchor + "\n        from ._shared_scope import tool_context\n"
                             "        with tool_context(args):\n"
                             "            return self._shared_handle_tool_call(tool_name, args, **kwargs)\n\n"
                             "    def _shared_handle_tool_call(self, tool_name: str, args: dict, **kwargs) -> str:",
                             "tool dispatcher")
    if "self._backend._scope_session_id" not in entry:
        anchor = "        self._backend = self._create_backend()"
        entry = replace_once(entry, anchor, anchor + "\n        if self._backend is not None:\n"
                             "            from ._shared_scope import project_id\n"
                             "            self._backend._scope_session_id = session_id\n"
                             "            self._backend._scope_project_id = project_id(\n"
                             "                kwargs.get('cwd') or kwargs.get('workspace_dir'))",
                             "session context")
    if "# Local self-hosted shared-v2 scope controls." not in entry:
        entry += f'''\n\n# Local self-hosted shared-v2 scope controls.
for _schema in (SEARCH_SCHEMA, ADD_SCHEMA, UPDATE_SCHEMA, DELETE_SCHEMA):
    _schema["parameters"]["properties"].update({{
        "scope": {{"type": "string", "description": {SCOPE_DESCRIPTION!r},
                  "enum": ["auto", "personal", "project", "private", "session", "global", "legacy"]}},
        "project_id": {{"type": "string"}}, "session_id": {{"type": "string"}}, "owner_agent": {{"type": "string"}},
    }})
'''
    ast.parse(backend)
    ast.parse(entry)
    lock_source = ROOT / "integrations/agent-plugin-core/python/local_delivery.py"
    if not lock_source.exists():
        lock_source = payload / "_delivery_lock.py"
    assets = {"_shared_scope.py": (payload / "_shared_scope.py").read_bytes(),
              "_durable.py": (payload / "_durable.py").read_bytes(),
              "_durable_worker.py": (payload / "_durable_worker.py").read_bytes(),
              "_delivery_lock.py": lock_source.read_bytes()}
    # All structural checks pass before changing the installed host files.
    if backup_dir is not None:
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(mode=0o700)
        for existing in (backend_path, entry_path, *(path / name for name in assets),
                         path / "LOCAL_SHARED_SCOPE_VERSION"):
            if existing.exists():
                shutil.copy2(existing, backup_dir / existing.name)
    for name, content in assets.items():
        (path / name).write_bytes(content)
    backend_path.write_text(backend)
    entry_path.write_text(entry)
    (path / "LOCAL_SHARED_SCOPE_VERSION").write_text("shared-v2.official-first.20261022\n")
