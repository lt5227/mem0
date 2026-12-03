"""Guarded installation must cover the bundled provider, not just standalone."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def patcher():
    spec = importlib.util.spec_from_file_location("patch_hermes_shared_scope", ROOT / "scripts/patch_hermes_shared_scope.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUNDLED_PREFETCH = '''class Provider:
    def _start_prefetch(self, query: str) -> None:
        backend = self._backend
        def _run():
            body = ""
            try:
                results = backend.search(
                    query, filters=self._read_filters(), top_k=10, rerank=False,
                )
                body = str(results)
            except Exception:
                pass
            self.result = body
        _run()
'''


def test_bundled_provider_search_gets_automatic_context():
    updated = patcher().patch_prefetch(BUNDLED_PREFETCH)
    assert "automatic_search_call(backend.search," in updated
    assert "top_k=10, rerank=False" in updated
    assert updated == patcher().patch_prefetch(updated)
    compile(updated, "patched", "exec")


def test_standalone_provider_keeps_existing_automatic_wrapper():
    source = (ROOT / "integrations/hermes-plugin-mem0/__init__.py").read_text()
    assert patcher().patch_prefetch(source) == source


def test_unknown_prefetch_shape_is_rejected():
    with pytest.raises(RuntimeError, match="prefetch"):
        patcher().patch_prefetch("class Provider:\n    def _start_prefetch(self, query):\n        self.changed(query)\n")


def test_unknown_host_does_not_get_partially_patched(tmp_path):
    (tmp_path / "__init__.py").write_text("class Unexpected: pass\n")
    (tmp_path / "_backend.py").write_text("class Unexpected: pass\n")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(RuntimeError):
        patcher().patch_hermes(tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_bundled_prefetch_marks_http_automatic_without_leaking(monkeypatch):
    monkeypatch.setenv("MEM0_SCOPE_POLICY", "shared-v2")
    monkeypatch.setenv("MEM0_PROJECT_ID", "repo")
    module_name = "guarded_hermes_fixture._shared_scope"
    spec = importlib.util.spec_from_file_location(module_name, ROOT / "integrations/hermes-plugin-mem0/_shared_scope.py")
    scope = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "guarded_hermes_fixture", types.ModuleType("guarded_hermes_fixture"))
    monkeypatch.setitem(sys.modules, module_name, scope)
    spec.loader.exec_module(scope)
    seen = []

    class Backend:
        def search(self, query, **kwargs):
            path, values = scope.adapt_request(self, "POST", "/search", {"json": {"query": query, **kwargs}})
            seen.append((path, values["json"]))
            return []

    namespace = {"__name__": "guarded_hermes_fixture", "__package__": "guarded_hermes_fixture"}
    exec(patcher().patch_prefetch(BUNDLED_PREFETCH), namespace)
    provider = namespace["Provider"]()
    provider._backend = Backend()
    provider._read_filters = lambda: {"user_id": "test-user"}
    provider._start_prefetch("relevant context")
    provider._backend.search("manual lookup", filters={"user_id": "test-user"})
    assert seen[0][0] == "/v1/shared-memory/search"
    assert seen[0][1]["automatic"] is True
    assert seen[1][1]["automatic"] is False
