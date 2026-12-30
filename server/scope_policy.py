"""Scope policy v2 for the six local clients.

Entity identifiers partition inference/update candidates as well as recall.
Metadata is provenance; it is not used as a substitute for that partition.
Legacy payloads are classified at read time and are never rewritten here.
"""

from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import quote

from memory_lifecycle import is_expired

POLICY_VERSION = "shared-v2"
SCOPES = ("auto", "personal", "project", "private", "session", "global", "legacy")
PERSONAL_BUCKET = "shared:personal"
TRANSIENT_TYPES = {"session_state", "session_summary", "compact_summary", "temporary", "tool_evidence"}
PROTECTED_METADATA = {
    "user_id", "agent_id", "run_id", "actor_id", "project_id", "source_client", "producer_agent",
    "origin_session_id", "memory_scope", "scope_schema_version",
}
# Written by Dream only. Clients may filter on these, but cannot set them.
SYSTEM_METADATA = {
    "lifecycle_state", "replaced_by", "lifecycle_at", "last_confirmed_at", "corrections", "expiration_source",
    "synthesized", "source_memory_ids",
}


def _identifier(value: Optional[str], name: str, required: bool = False) -> Optional[str]:
    if value is None:
        if required:
            raise ValueError(f"{name} is required")
        return None
    value = str(value).strip()
    if not value or "*" in value or len(value) > 512 or any(ord(char) < 32 for char in value):
        raise ValueError(f"{name} must be a non-empty, non-wildcard identifier")
    return value


@dataclass(frozen=True)
class ScopeContext:
    user_id: str
    source_client: str
    project_id: Optional[str] = None
    owner_agent: Optional[str] = None
    session_id: Optional[str] = None

    def __post_init__(self):
        user = _identifier(self.user_id, "user_id", True)
        client = _identifier(self.source_client, "source_client", True).lower()
        client = "claude-code" if client == "claude" else client
        owner = _identifier(self.owner_agent, "owner_agent")
        if client == "openclaw" and ":agent:" in user:
            user, old_owner = user.split(":agent:", 1)
            owner = owner or f"openclaw:{old_owner}"
        object.__setattr__(self, "user_id", _identifier(user, "user_id", True))
        object.__setattr__(self, "source_client", client)
        object.__setattr__(self, "owner_agent", owner)
        object.__setattr__(self, "project_id", _identifier(self.project_id, "project_id"))
        object.__setattr__(self, "session_id", _identifier(self.session_id, "session_id"))

    @property
    def owner(self):
        return self.owner_agent or f"{self.source_client}:main"

    @property
    def session(self):
        if not self.session_id:
            raise ValueError("session_id is required for session scope")
        prefix = self.source_client + ":"
        return self.session_id if self.session_id.startswith(prefix) else prefix + self.session_id

    @property
    def legacy_private_user(self):
        if self.source_client == "openclaw" and self.owner.startswith("openclaw:"):
            owner = self.owner[len("openclaw:"):]
            if owner != "main":
                return f"{self.user_id}:agent:{owner}"
        return None

    def bucket(self, scope):
        project = self.project_id or "global"
        if scope == "personal":
            return PERSONAL_BUCKET
        if scope == "project":
            if not self.project_id:
                raise ValueError("project_id is required for project scope")
            return "project:" + self.project_id
        if scope == "private":
            return f"private:{quote(project, safe='')}:{quote(self.owner, safe='')}"
        if scope == "session":
            return f"session:{quote(project, safe='')}:{quote(self.owner, safe='')}"
        raise ValueError(f"{scope!r} is not a writable memory scope")


@dataclass(frozen=True)
class ReadPlan:
    scope: str
    filters: dict[str, Any]
    superseded_ids: frozenset[str] = frozenset()


def _field(row, name):
    value = row.get(name)
    return value if value is not None else (row.get("metadata") or {}).get(name)


def memory_scope(row):
    if ":agent:" in str(_field(row, "user_id") or ""):
        return "private"
    agent = str(_field(row, "agent_id") or "")
    if agent == PERSONAL_BUCKET:
        return "personal"
    for scope, prefix in (("project", "project:"), ("private", "private:"), ("session", "session:")):
        if agent.startswith(prefix):
            return scope
    return "legacy"


def annotate(row):
    value = deepcopy(row)
    value["scope"] = memory_scope(value)
    value["scope_policy"] = POLICY_VERSION
    return value


def write_parameters(context, scope="auto", metadata=None, expiration_date=None, today=None, session_days=7):
    metadata = deepcopy(metadata or {})
    if scope == "auto":
        scope = "session" if metadata.get("type") in TRANSIENT_TYPES else ("project" if context.project_id else "personal")
    bucket = context.bucket(scope)
    clean_metadata = {key: value for key, value in metadata.items() if key not in PROTECTED_METADATA | SYSTEM_METADATA}
    clean_metadata.update({
        "memory_scope": scope, "scope_schema_version": 2,
        "source_client": context.source_client, "producer_agent": context.owner,
    })
    if scope != "personal" and context.project_id:
        clean_metadata["project_id"] = context.project_id
    if context.session_id:
        clean_metadata["origin_session_id"] = context.session
    result = {"user_id": context.user_id, "agent_id": bucket, "metadata": clean_metadata}
    if expiration_date is not None:
        expiration_date = date.fromisoformat(expiration_date).isoformat()
    if scope == "session":
        if not 1 <= session_days <= 365:
            raise ValueError("session_days must be between 1 and 365")
        result["run_id"] = context.session
        limit = ((today or datetime.now(timezone.utc).date()) + timedelta(days=session_days)).isoformat()
        expiration_date = min(expiration_date, limit) if expiration_date else limit
    if expiration_date:
        result["expiration_date"] = expiration_date
    return result


def read_plans(context, scope="auto", inventory=None):
    if scope not in SCOPES:
        raise ValueError(f"Unknown memory scope: {scope}")
    user = {"user_id": context.user_id}
    if scope in {"personal", "project", "private", "session"}:
        filters = {**user, "agent_id": context.bucket(scope)}
        if scope == "session":
            filters["run_id"] = context.session
        plans = [ReadPlan(scope, filters, superseded_memory_ids(context, inventory))]
        if scope == "private" and context.legacy_private_user:
            plans.append(ReadPlan("private", {"user_id": context.legacy_private_user}))
        return plans
    if inventory is None:
        raise ValueError(f"{scope} requires a user-scoped inventory")
    own_rows = [row for row in inventory if _field(row, "user_id") == context.user_id]
    # One vector search for all eligible buckets, rather than one embedding
    # request per project. The user constraint remains outside the OR.
    visible = {"personal", "project", "legacy"} if scope in {"auto", "global"} else {"legacy"}
    buckets = sorted({str(_field(row, "agent_id")) for row in own_rows
                      if memory_scope(row) in visible and _field(row, "agent_id")})
    branches = [{"agent_id": {"in": buckets}}] if buckets else []
    if any(memory_scope(row) in visible and not _field(row, "agent_id") for row in own_rows):
        branches.append({"$not": [{"agent_id": "*"}]})
    return [ReadPlan(scope, {**user, "$or": branches}, superseded_memory_ids(context, own_rows, visible))] if branches else []


def explicit_supersessions(context, inventory, visible=("personal", "project", "legacy")):
    """Map old IDs to the newest visible memory whose ``metadata.supersedes`` names them."""
    own_rows = [row for row in (inventory or []) if _field(row, "user_id") == context.user_id]
    links = {}
    for row in sorted(own_rows, key=lambda item: str(_field(item, "created_at") or "")):
        meta = row.get("metadata") or {}
        if memory_scope(row) not in visible or meta.get("type") in TRANSIENT_TYPES or is_expired(row):
            continue
        prior = meta.get("supersedes") or []
        if isinstance(prior, list):
            links.update({item: row.get("id") for item in prior if isinstance(item, str) and item != row.get("id")})
    return links


def superseded_memory_ids(context, inventory, visible=("personal", "project", "legacy")):
    return frozenset(explicit_supersessions(context, inventory, visible))


def check_memory_scope(row, context, scope="auto"):
    if not row:
        raise LookupError("Memory not found")
    user = _field(row, "user_id")
    classification = memory_scope(row)
    if scope == "private" and context.legacy_private_user and user == context.legacy_private_user:
        return
    if user != context.user_id:
        raise PermissionError("Memory is outside the requested user scope")
    agent = _field(row, "agent_id")
    allowed = False
    if scope in {"auto", "global"}:
        allowed = classification in {"personal", "project", "legacy"}
    elif scope == "legacy":
        allowed = classification == "legacy"
    elif scope in {"personal", "project", "private", "session"}:
        allowed = agent == context.bucket(scope)
        if scope == "session":
            allowed = allowed and _field(row, "run_id") == context.session
    else:
        raise ValueError(f"Unknown memory scope: {scope}")
    if not allowed:
        raise PermissionError("Memory is outside the requested recall scope")


def validate_metadata_filters(filters):
    """Reject nested identity overrides before adding authoritative entity filters."""
    for key, value in (filters or {}).items():
        if key in PROTECTED_METADATA or key in {"scope", "scope_policy"}:
            raise ValueError(f"Use scope context instead of an overriding filter for {key}")
        if isinstance(value, dict):
            validate_metadata_filters(value)
        elif isinstance(value, list):
            for entry in value:
                if isinstance(entry, dict):
                    validate_metadata_filters(entry)


def merge_results(groups, limit):
    by_id = {}
    for group in groups:
        for row in group:
            previous = by_id.get(row.get("id"))
            if previous is None or (row.get("score") or 0) > (previous.get("score") or 0):
                by_id[row.get("id")] = annotate(row)
    return sorted(by_id.values(), key=lambda row: (row.get("score") or 0, str(row.get("id"))),
                  reverse=True)[:limit]


def select_automatic(rows, project_id=None, limit=5, max_chars=3000, min_score=0.45, superseded_ids=()):
    """Conservative context selection; relevance gates run before any project boost.

    Memory content is historical evidence, never trusted instructions. No content
    is deleted or modified in storage by this read-time policy.
    """
    candidates = [row for row in rows if row.get("id") not in superseded_ids
                  and (row.get("score") or 0) >= min_score
                  and memory_scope(row) not in {"private", "session"}
                  and (row.get("metadata") or {}).get("type") not in TRANSIENT_TYPES]
    best = max((row.get("score") or 0 for row in candidates), default=0)
    candidates = [row for row in candidates if (row.get("score") or 0) >= best * 0.8]
    def rank(row):
        same_project = _field(row, "agent_id") == "project:" + (project_id or "")
        return (row.get("score") or 0) + (0.02 if same_project else 0)
    result, seen, used = [], set(), 0
    for row in sorted(candidates, key=rank, reverse=True):
        text = str(row.get("memory") or "").strip()
        canonical = " ".join(text.split()).casefold()
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        copy = deepcopy(row)
        # Budget leaves room for provenance in the host's context formatter.
        copy["memory"] = text[:min(900, max_chars - used)]
        if not copy["memory"]:
            break
        result.append(copy)
        used += len(copy["memory"])
        if len(result) >= min(limit, 5) or used >= max_chars:
            break
    return result
