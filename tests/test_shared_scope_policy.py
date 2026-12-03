"""Contract tests for the local six-client scope policy (no production data)."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

from scope_policy import (  # noqa: E402
    ScopeContext,
    annotate,
    check_memory_scope,
    read_plans,
    write_parameters,
)


def context(**overrides):
    return ScopeContext(user_id="lilei", source_client="codex", project_id="mem0ai-mem0", **overrides)


def test_project_identity_is_shared_by_all_six_clients():
    clients = ["codex", "claude-code", "zcode", "hermes", "opencode", "openclaw"]
    buckets = {
        write_parameters(ScopeContext("lilei", client, "mem0ai-mem0"), "project")["agent_id"]
        for client in clients
    }
    assert buckets == {"project:mem0ai-mem0"}


def test_default_reads_all_public_projects_and_legacy_in_one_query():
    inventory = [{"user_id": "lilei", "agent_id": agent} for agent in
                 ["shared:personal", "project:mem0ai-mem0", "project:other", "hermes"]]
    plans = read_plans(context(), "auto", inventory)
    assert len(plans) == 1
    assert plans[0].filters["user_id"] == "lilei"
    assert set(plans[0].filters["$or"][0]["agent_id"]["in"]) == {row["agent_id"] for row in inventory}


def test_unknown_project_never_becomes_a_plugin_install_directory():
    ctx = ScopeContext("lilei", "hermes")
    assert len(read_plans(ctx, "auto", [])) == 0
    with pytest.raises(ValueError, match="project_id"):
        write_parameters(ctx, "project")
    assert write_parameters(ctx, "auto")["agent_id"] == "shared:personal"


def test_long_term_memory_uses_session_as_provenance_not_dedup_scope():
    params = write_parameters(context(session_id="turn-1"), "project")
    assert "run_id" not in params
    assert params["metadata"]["origin_session_id"] == "codex:turn-1"


def test_session_expiry_and_identity_are_explicit():
    params = write_parameters(context(session_id="s1"), "session", today=date(2026, 10, 16))
    assert params["expiration_date"] == "2026-10-23"
    assert params["run_id"] == "codex:s1"
    assert params["agent_id"].startswith("session:")


def test_metadata_cannot_reassign_scope_or_source():
    params = write_parameters(context(), "project", metadata={
        "user_id": "other", "memory_scope": "personal", "project_id": "other",
        "source_client": "openclaw", "type": "decision",
    })
    assert params["user_id"] == "lilei"
    assert params["agent_id"] == "project:mem0ai-mem0"
    assert params["metadata"]["memory_scope"] == "project"
    assert params["metadata"]["source_client"] == "codex"
    assert params["metadata"]["type"] == "decision"
    assert "user_id" not in params["metadata"]


def test_old_project_memory_is_readable_without_rewriting_its_payload():
    row = {"id": "old", "memory": "old fact", "user_id": "lilei", "agent_id": "project:mem0ai-mem0"}
    before = dict(row)
    check_memory_scope(row, context(), "auto")
    assert annotate(row)["scope"] == "project"
    assert row == before


def test_another_project_is_readable_but_private_remains_owner_scoped():
    check_memory_scope({"user_id": "lilei", "agent_id": "project:isug"}, context(), "auto")
    private = write_parameters(context(owner_agent="codex:worker"), "private")
    row = {"user_id": private["user_id"], "agent_id": private["agent_id"],
           "metadata": private["metadata"]}
    with pytest.raises(PermissionError):
        check_memory_scope(row, context(), "auto")
    with pytest.raises(PermissionError):
        check_memory_scope(row, context(owner_agent="codex:another"), "private")
    check_memory_scope(row, context(owner_agent="codex:worker"), "private")


def test_global_recall_inventories_only_public_scope_names():
    inventory = [
        {"user_id": "lilei", "agent_id": "project:isug"},
        {"user_id": "lilei", "agent_id": "private:x:owner"},
        {"user_id": "lilei", "agent_id": "hermes"},
        {"user_id": "lilei:agent:worker", "agent_id": "project:hidden"},
        {"user_id": "another", "agent_id": "project:other"},
    ]
    plans = read_plans(context(), "global", inventory)
    agents = plans[0].filters["$or"][0]["agent_id"]["in"]
    assert set(agents) == {"project:isug", "hermes"}


def test_unclassified_hermes_memories_are_explicit_legacy_not_personal():
    row = {"user_id": "lilei", "agent_id": "hermes"}
    assert annotate(row)["scope"] == "legacy"
    check_memory_scope(row, context(), "auto")
    check_memory_scope(row, context(), "legacy")
    assert any("hermes" in plan.filters["$or"][0]["agent_id"]["in"]
               for plan in read_plans(context(), "legacy", [row]))


def test_openclaw_old_private_user_namespace_stays_owner_scoped():
    ctx = ScopeContext("lilei:agent:researcher", "openclaw", "mem0ai-mem0")
    assert ctx.user_id == "lilei"
    assert ctx.owner == "openclaw:researcher"
    row = {"user_id": "lilei:agent:researcher", "memory": "old private fact"}
    check_memory_scope(row, ctx, "private")
    with pytest.raises(PermissionError):
        check_memory_scope(row, context(), "global")


@pytest.mark.parametrize("scope", ["global", "legacy"])
def test_broad_read_scopes_are_not_implicit_write_targets(scope):
    with pytest.raises(ValueError):
        write_parameters(context(), scope)


def test_confirmed_preference_can_be_shared_explicitly_without_project_identity():
    params = write_parameters(ScopeContext("lilei", "hermes"), "personal", metadata={"type": "preference"})
    assert params["agent_id"] == "shared:personal"
    assert "project_id" not in params["metadata"]


def test_temporary_capture_is_not_promoted_to_a_project_decision():
    params = write_parameters(context(session_id="s1"), "auto", metadata={"type": "session_state"})
    assert params["metadata"]["memory_scope"] == "session"


@pytest.mark.parametrize("user_id", ["", "*", "   "])
def test_wildcard_or_empty_user_is_never_a_shared_identity(user_id):
    with pytest.raises(ValueError):
        ScopeContext(user_id, "codex")
