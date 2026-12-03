"""User-wide discovery must not widen mutations or automatic context injection."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from scope_policy import (  # noqa: E402
    ScopeContext,
    check_memory_scope,
    select_automatic,
    write_parameters,
)


def test_other_project_and_unclassified_history_are_default_readable():
    ctx = ScopeContext("test-user", "codex", "current")
    for agent in ("project:elsewhere", "hermes", None):
        check_memory_scope({"user_id": "test-user", "agent_id": agent}, ctx)
    with pytest.raises(PermissionError):
        check_memory_scope({"user_id": "another", "agent_id": "project:elsewhere"}, ctx)
    with pytest.raises(PermissionError):
        check_memory_scope({"user_id": "test-user", "agent_id": "project:elsewhere"}, ctx, "project")


def test_no_project_durable_capture_is_personal_without_expiry():
    params = write_parameters(ScopeContext("test-user", "hermes"), metadata={"type": "task_learning"})
    assert params["agent_id"] == "shared:personal"
    assert "expiration_date" not in params
    assert "run_id" not in params


def test_automatic_gate_precedes_project_boost_and_excludes_transient():
    rows = [
        {"id": "relevant", "memory": "shared fact", "score": 0.7, "agent_id": "project:other"},
        {"id": "noise", "memory": "unrelated", "score": 0.1, "agent_id": "project:current"},
        {"id": "temp", "memory": "old conversation", "score": 0.9, "metadata": {"type": "session_summary"}},
    ]
    assert [r["id"] for r in select_automatic(rows, "current")] == ["relevant"]


def test_automatic_context_is_bounded_and_exact_duplicates_are_removed():
    rows = [{"id": str(i), "memory": "x" * 2000, "score": 0.8} for i in range(20)]
    result = select_automatic(rows, "current")
    assert len(result) == 1
    assert sum(len(r["memory"]) for r in result) <= 3000


def test_explicitly_superseded_history_remains_manually_readable():
    old = {"id": "old-rule", "user_id": "test-user", "agent_id": "project:other",
           "memory": "old policy", "score": 0.95}
    ctx = ScopeContext("test-user", "codex", "current")
    check_memory_scope(old, ctx)
    assert select_automatic([old], "current", superseded_ids={"old-rule"}) == []
    assert old["memory"] == "old policy"


def test_only_this_users_active_public_records_can_supersede_history():
    from scope_policy import read_plans
    ctx = ScopeContext("test-user", "codex", "current")
    rows = [
        {"id": "new", "user_id": "test-user", "agent_id": "project:other", "metadata": {"supersedes": ["old"]}},
        {"id": "alien", "user_id": "another", "agent_id": "project:other", "metadata": {"supersedes": ["keep"]}},
        {"id": "private", "user_id": "test-user", "agent_id": "private:other:x", "metadata": {"supersedes": ["keep"]}},
        {"id": "expired", "user_id": "test-user", "agent_id": "project:other", "expiration_date": "2000-01-01", "metadata": {"supersedes": ["keep"]}},
    ]
    assert read_plans(ctx, inventory=rows)[0].superseded_ids == frozenset({"old"})
