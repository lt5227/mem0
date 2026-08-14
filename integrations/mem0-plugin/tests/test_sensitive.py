"""Tests for deterministic credential blocking on memory writes."""

from __future__ import annotations

import pytest


def test_rejects_api_key_by_default(monkeypatch):
    from _sensitive import protect_payload

    monkeypatch.delenv("MEM0_SENSITIVE_POLICY", raising=False)
    with pytest.raises(ValueError, match="blocked"):
        protect_payload({"messages": [{"role": "user", "content": "OPENAI_API_KEY=sk-abcdefghijklmnop1234"}]})


def test_redacts_instead_of_rejecting(monkeypatch):
    from _sensitive import protect_payload

    monkeypatch.setenv("MEM0_SENSITIVE_POLICY", "redact")
    payload = protect_payload(
        {"messages": [{"role": "user", "content": "password=correct-horse-battery-staple"}]}
    )
    assert payload["messages"][0]["content"] == "[REDACTED_SECRET]"


def test_safe_memory_is_unchanged(monkeypatch):
    from _sensitive import protect_payload

    monkeypatch.setenv("MEM0_SENSITIVE_POLICY", "reject")
    payload = {"text": "The project uses Hatch and Python 3.12."}
    assert protect_payload(payload) == payload


def test_allow_policy_disables_guard(monkeypatch):
    from _sensitive import protect_payload

    monkeypatch.setenv("MEM0_SENSITIVE_POLICY", "allow")
    payload = {"text": "api_key=not-for-production-123456"}
    assert protect_payload(payload) == payload


def test_rejects_secret_in_metadata(monkeypatch):
    from _sensitive import protect_payload

    monkeypatch.setenv("MEM0_SENSITIVE_POLICY", "reject")
    with pytest.raises(ValueError, match="metadata"):
        protect_payload({"text": "safe", "metadata": {"api_key": "abcdefghijklmnop"}})


def test_redacts_nested_metadata_secret(monkeypatch):
    from _sensitive import protect_payload

    monkeypatch.setenv("MEM0_SENSITIVE_POLICY", "redact")
    payload = protect_payload(
        {"text": "safe", "metadata": {"nested": {"access_token": "abcdefghijklmnop"}}}
    )
    assert payload["metadata"]["nested"]["access_token"] == "[REDACTED_SECRET]"
