"""Tests for Platform/self-hosted backend compatibility."""

from __future__ import annotations


def test_platform_is_default(monkeypatch):
    from _backend import endpoint, resolve_mode

    monkeypatch.delenv("MEM0_MODE", raising=False)
    assert resolve_mode() == "platform"
    assert endpoint("search") == "https://api.mem0.ai/v3/memories/search/"


def test_self_hosted_endpoint_and_auth(monkeypatch):
    from _backend import auth_headers, endpoint, is_configured

    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    monkeypatch.setenv("MEM0_API_URL", "http://127.0.0.1:8888/")
    assert endpoint("add") == "http://127.0.0.1:8888/memories"
    assert endpoint("search") == "http://127.0.0.1:8888/search"
    assert auth_headers("local-key")["X-API-Key"] == "local-key"
    assert "Authorization" not in auth_headers("local-key")
    assert is_configured("") is True


def test_self_hosted_add_maps_project_to_agent(monkeypatch):
    from _backend import adapt_add_payload

    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    payload = adapt_add_payload(
        {
            "text": "Use Hatch for Python environments",
            "user_id": "lilei",
            "app_id": "mem0ai-mem0",
            "metadata": {"type": "decision"},
        }
    )
    assert payload["agent_id"] == "project:mem0ai-mem0"
    assert payload["messages"] == [{"role": "user", "content": "Use Hatch for Python environments"}]
    assert "app_id" not in payload
    assert "text" not in payload


def test_self_hosted_filters_map_app_and_flatten_metadata(monkeypatch):
    from _backend import adapt_filters

    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    filters = {
        "AND": [
            {"user_id": "lilei"},
            {"app_id": "mem0ai-mem0"},
            {"metadata": {"type": "decision"}},
        ]
    }
    assert adapt_filters(filters) == {
        "user_id": "lilei",
        "agent_id": "project:mem0ai-mem0",
        "type": "decision",
    }


def test_self_hosted_response_restores_app_id(monkeypatch):
    from _backend import normalize_response

    monkeypatch.setenv("MEM0_MODE", "self-hosted")
    response = normalize_response({"results": [{"id": "1", "agent_id": "project:mem0ai-mem0"}]})
    assert response["results"][0]["app_id"] == "mem0ai-mem0"


def test_platform_payload_is_unchanged(monkeypatch):
    from _backend import adapt_add_payload, adapt_filters

    monkeypatch.setenv("MEM0_MODE", "platform")
    payload = {"text": "remember me", "user_id": "u", "app_id": "p"}
    filters = {"AND": [{"user_id": "u"}, {"app_id": "p"}]}
    assert adapt_add_payload(payload) == payload
    assert adapt_filters(filters) == filters
