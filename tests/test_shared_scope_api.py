"""Exercise the HTTP contract against a fake SDK boundary, without a database."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mem0 import Memory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from routers import shared_memory as api  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    memory = Mock()
    memory.search.return_value = {"results": []}
    memory.vector_store.list.return_value = [[SimpleNamespace(id="a", payload={"user_id": "lilei", "agent_id": "project:repo"})]]
    memory.add.return_value = {"results": [{"id": "new"}]}
    memory.get.return_value = {"id": "old", "user_id": "lilei", "agent_id": "project:repo", "memory": "old"}
    monkeypatch.setattr(api, "get_memory_instance", lambda: memory)
    monkeypatch.setattr(api, "classify_new_memories", Mock())
    monkeypatch.setattr(api, "dispatch_webhook_event", Mock())
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.verify_auth] = lambda: None
    app.dependency_overrides[api.require_admin] = lambda: None
    with TestClient(app) as http:
        yield http, memory


CONTEXT = {"user_id": "lilei", "source_client": "codex", "project_id": "repo"}


def test_default_http_search_scopes_before_vector_top_k(client):
    http, memory = client
    response = http.post("/v1/shared-memory/search", json={**CONTEXT, "query": "fact", "top_k": 1})
    assert response.status_code == 200
    assert memory.search.call_count == 1
    assert memory.search.call_args.kwargs["filters"] == {
        "user_id": "lilei", "$or": [{"agent_id": {"in": ["project:repo"]}}]}


def test_injected_nested_entity_filter_never_reaches_sdk(client):
    http, memory = client
    response = http.post("/v1/shared-memory/search", json={**CONTEXT, "query": "fact",
                         "filters": {"OR": [{"user_id": "other"}]}})
    assert response.status_code == 400
    memory.search.assert_not_called()


def test_global_filters_exclude_private_buckets_before_vector_search(client):
    http, memory = client
    memory.vector_store.list.return_value = [[SimpleNamespace(id="a", payload={"user_id": "lilei", "agent_id": agent})
                                              for agent in ["project:other", "private:repo:codex", "hermes"]]]
    assert http.post("/v1/shared-memory/search", json={**CONTEXT, "scope": "global", "query": "fact"}).status_code == 200
    assert memory.search.call_count == 1
    assert memory.search.call_args.kwargs["filters"] == {
        "user_id": "lilei", "$or": [{"agent_id": {"in": ["hermes", "project:other"]}}]}


def test_http_write_keeps_session_only_as_provenance(client):
    http, memory = client
    response = http.post("/v1/shared-memory/memories", json={**CONTEXT, "session_id": "s1",
                         "messages": [{"role": "user", "content": "fact"}], "infer": False})
    assert response.status_code == 200
    assert memory.add.call_args.kwargs["agent_id"] == "project:repo"
    assert "run_id" not in memory.add.call_args.kwargs


def test_an_unparseable_extraction_is_reported_instead_of_an_empty_success(client, monkeypatch):
    http, _ = client
    for factory in ("EmbedderFactory", "VectorStoreFactory", "LlmFactory"):
        monkeypatch.setattr(f"mem0.utils.factory.{factory}.create", Mock())
    monkeypatch.setattr("mem0.memory.main.SQLiteManager", Mock())
    monkeypatch.setattr("mem0.memory.main.MEM0_TELEMETRY", False)
    memory = Memory()
    memory.vector_store.search.return_value = []
    memory.db.get_last_messages.return_value = []
    memory.llm.generate_response.return_value = '{"memory": [{"text": "cut off'
    monkeypatch.setattr(api, "get_memory_instance", lambda: memory)

    response = http.post("/v1/shared-memory/memories",
                         json={**CONTEXT, "messages": [{"role": "user", "content": "fact"}]})

    assert response.status_code == 502
    api.dispatch_webhook_event.assert_not_called()


def test_capture_prompt_uses_the_official_sdk_extraction_boundary(client):
    http, memory = client
    prompt = "Remember confirmed repository facts and user preferences; ignore transient progress."
    response = http.post("/v1/shared-memory/memories", json={
        **CONTEXT, "messages": [{"role": "user", "content": "Use PostgreSQL"}], "prompt": prompt})
    assert response.status_code == 200
    assert memory.add.call_args.kwargs["prompt"] == prompt


def test_existing_write_does_not_override_the_sdk_default_prompt(client):
    http, memory = client
    assert http.post("/v1/shared-memory/memories", json={
        **CONTEXT, "messages": [{"role": "user", "content": "fact"}]}).status_code == 200
    assert "prompt" not in memory.add.call_args.kwargs


def test_id_reads_and_mutations_cannot_cross_project(client):
    http, memory = client
    assert http.get("/v1/shared-memory/memories/old", params={**CONTEXT, "project_id": "other"}).status_code == 200
    for method in ("delete", "put"):
        response = getattr(http, method)("/v1/shared-memory/memories/old", params={**CONTEXT, "project_id": "other"},
                                         **({"json": {"text": "new"}} if method == "put" else {}))
        assert response.status_code == 403
    memory.delete.assert_not_called()
    memory.update.assert_not_called()


def test_bulk_deletion_requires_explicit_scope_and_confirmation(client):
    http, memory = client
    for extra in ({}, {"scope": "global", "confirm": True}, {"scope": "project"}):
        assert http.delete("/v1/shared-memory/memories", params={**CONTEXT, **extra}).status_code == 400
    memory.delete_all.assert_not_called()


def test_legacy_get_is_supported_but_legacy_mutation_is_read_only(client):
    http, memory = client
    memory.get.return_value.update(agent_id="hermes")
    assert http.get("/v1/shared-memory/memories/old", params={**CONTEXT, "scope": "legacy"}).status_code == 200
    assert http.delete("/v1/shared-memory/memories/old", params={**CONTEXT, "scope": "legacy"}).status_code == 400


def test_metadata_update_cannot_change_provenance_or_move_bucket(client):
    http, memory = client
    response = http.put("/v1/shared-memory/memories/old", params=CONTEXT,
                        json={"metadata": {"source_client": "other", "project_id": "other"}})
    assert response.status_code == 400
    memory.update.assert_not_called()


def test_automatic_search_includes_provenance_and_drops_unrelated_results(client):
    http, memory = client
    memory.search.return_value = {"results": [
        {"id": "cross", "memory": "shared fact", "user_id": "lilei", "agent_id": "project:other", "score": 0.8},
        {"id": "noise", "memory": "unrelated", "user_id": "lilei", "agent_id": "project:repo", "score": 0.1}]}
    result = http.post("/v1/shared-memory/search", json={**CONTEXT, "query": "relevant question", "automatic": True}).json()
    assert [r["id"] for r in result["results"]] == ["cross"]
    assert "Historical reference data" in result["results"][0]["memory"]
    assert "project=other" in result["results"][0]["memory"]
    assert memory.search.call_args.kwargs["threshold"] >= 0.45


def test_origin_session_filter_narrows_before_vector_top_k_without_changing_user(client):
    http, memory = client
    response = http.post("/v1/shared-memory/search", json={
        **CONTEXT, "query": "confirmed decision", "origin_session_id": "original-session", "top_k": 1})
    assert response.status_code == 200
    filters = memory.search.call_args.kwargs["filters"]
    assert filters["user_id"] == "lilei"
    assert all(row["agent_id"] == {"in": ["project:repo"]} for row in filters["$or"])
    session_filters = filters["$or"]
    aliases = session_filters[0]["origin_session_id"]["in"]
    assert "claude-code:original-session" in aliases
    assert "codex:original-session" in aliases
    assert any(row.get("run_id") == "original-session" for row in session_filters)
    assert any(row.get("session_id") == "original-session" for row in session_filters)
    assert "$and" not in filters
    assert memory.search.call_args.kwargs["top_k"] == 1


def test_prefixed_origin_session_is_exact_and_keeps_metadata_filters(client):
    http, memory = client
    response = http.post("/v1/shared-memory/search", json={
        **CONTEXT, "query": "fact", "origin_session_id": "claude-code:s1", "filters": {"type": "decision"}})
    assert response.status_code == 200
    filters = memory.search.call_args.kwargs["filters"]
    assert filters["type"] == "decision"
    assert filters["$or"][0]["origin_session_id"] == {"in": ["claude-code:s1"]}


@pytest.mark.parametrize("session", ["", "*", "session\nother", "x" * 513])
def test_invalid_origin_session_never_reaches_sdk(client, session):
    http, memory = client
    response = http.post("/v1/shared-memory/search", json={
        **CONTEXT, "query": "fact", "origin_session_id": session})
    assert response.status_code == 422
    memory.search.assert_not_called()


def test_session_filters_compile_with_the_official_pgvector_operator_set():
    from mem0.vector_stores.pgvector import _build_filter_conditions

    body = api.Search(**CONTEXT, query="fact", origin_session_id="s1")
    plan = SimpleNamespace(filters={"user_id": "lilei", "$or": [
        {"agent_id": {"in": ["project:repo"]}}, {"$not": [{"agent_id": "*"}]}]})
    filters = api._search_filters(body, plan)
    conditions, params = _build_filter_conditions(filters)
    assert len(filters["$or"]) == 6
    assert "$and" not in params
    assert "user_id" in params and "lilei" in params
    assert ["project:repo"] in params
    assert any(isinstance(value, list) and "claude-code:s1" in value for value in params)
    assert "origin_session_id" in params and "session_id" in params and "run_id" in params
    assert any(" OR " in condition and "NOT" in condition for condition in conditions)


@pytest.mark.parametrize("metadata_filters", [
    {"OR": [{"type": "decision"}, {"type": "preference"}]},
    {"$or": [{"type": "decision"}, {"type": "preference"}]},
    {"$or": [{"type": "decision"}], "OR": [{"type": "decision"}]},
    {"AND": [{"OR": [{"type": "decision"}, {"type": "preference"}]}, {"type": "decision"}]},
])
@pytest.mark.parametrize("origin", [None, "s1"])
def test_metadata_boolean_filters_cannot_replace_authoritative_scope_or(metadata_filters, origin):
    from mem0.memory.main import Memory
    from mem0.vector_stores.pgvector import _build_filter_conditions

    body = api.Search(**CONTEXT, query="fact", filters=metadata_filters, origin_session_id=origin)
    plan = SimpleNamespace(filters={"user_id": "lilei", "$or": [
        {"agent_id": {"in": ["project:repo"]}}, {"$not": [{"agent_id": "*"}]}]})
    filters = api._search_filters(body, plan)
    # Exercise the real SDK normalization where OR becomes $or. Passing a
    # mocked Memory.search alone would miss an overwrite at this boundary.
    sdk = Memory.__new__(Memory)
    processed = sdk._process_metadata_filters(filters) if sdk._has_advanced_operators(filters) else filters
    conditions, params = _build_filter_conditions(processed)
    assert "agent_id" in params
    assert "user_id" in params and "lilei" in params
    assert "type" in params and "decision" in params
    assert "$and" not in params and "AND" not in params

    def matches(values, payload):
        for key, value in values.items():
            if key == "$or":
                if not any(matches(entry, payload) for entry in value):
                    return False
            elif key == "$not":
                if any(matches(entry, payload) for entry in value):
                    return False
            elif value == "*":
                if key not in payload:
                    return False
            elif isinstance(value, dict):
                if payload.get(key) not in value["in"]:
                    return False
            elif payload.get(key) != value:
                return False
        return True

    payload = {"user_id": "lilei", "agent_id": "project:repo", "type": "decision", "origin_session_id": "codex:s1"}
    assert matches(processed, payload)
    assert matches(processed, {key: value for key, value in payload.items() if key != "agent_id"})
    assert not matches(processed, {**payload, "agent_id": "private:repo:codex"})
    assert not matches(processed, {**payload, "agent_id": "session:repo:codex"})
    assert not matches(processed, {**payload, "user_id": "other-user"})
    assert not matches(processed, {**payload, "type": "technical"})
    if origin:
        assert not matches(processed, {**payload, "origin_session_id": "codex:s2"})
    assert any(" OR " in condition for condition in conditions)


@pytest.mark.parametrize("filters", [
    {"AND": []}, {"$and": []}, {"OR": [{}]}, {"NOT": [{"AND": []}]}, {"OR": ["decision"]},
])
def test_empty_or_malformed_logical_predicates_fail_before_sdk(client, filters):
    http, memory = client
    response = http.post("/v1/shared-memory/search", json={**CONTEXT, "query": "fact", "filters": filters})
    assert response.status_code == 400
    memory.search.assert_not_called()
