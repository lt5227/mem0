"""Record, apply, reject and undo single lifecycle changes.

Nothing here deletes a memory. Every change is a payload mark on one row, written
together with a ``dream_decisions`` record that says why and how to take it back.
"""

import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import db
from dream.judge import Proposal, effective_date
from memory_lifecycle import ACTIVE, MERGED, SUPERSEDED, Resolver, field_of, is_expired
from memory_store import LINK_KEYS, get_memory_row, patch_memory_payload
from models import DreamDecision
from scope_policy import TRANSIENT_TYPES, memory_scope
from server_state import get_memory_instance
from sqlalchemy import or_, select

PENDING, APPLIED, REJECTED, UNDONE, STALE = "pending", "applied", "rejected", "undone", "stale"

# Written by hand or by an explicit request, so a machine-made note may not retire them unseen.
CURATED_TYPES = {"decision", "preference", "convention", "requirement_final"}

# Checking a row and marking it are two steps; one change at a time keeps them together.
_apply_lock = threading.RLock()


class Conflict(ValueError):
    """The stored memories changed, so this decision no longer fits them."""


def memory_type(row: dict[str, Any]) -> str:
    return str(field_of(row, "type") or "")


def is_managed(row: dict[str, Any]) -> bool:
    """Whether Dream may judge or change this memory.

    Mirrored native files are replaced by their own sync, session notes expire by
    themselves, and patterns are kept by synthesis.
    """
    return (
        bool(row.get("memory"))
        and memory_type(row) not in TRANSIENT_TYPES | {"native_memory"}
        and memory_scope(row) != "session"
        and not field_of(row, "synthesized")
    )


def is_pinned(row: dict[str, Any]) -> bool:
    return field_of(row, "pinned") is True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(row: dict[str, Any] | None) -> str:
    return str((row or {}).get("hash") or "")


def _seen_before(session: Any, action: str, memory_id: str, target_id: str | None, row_hash: str) -> bool:
    """A decision that is open, applied, or was turned down is not proposed again for the same text."""
    statement = select(DreamDecision.id).where(
        DreamDecision.action == action,
        DreamDecision.memory_id == memory_id,
        DreamDecision.target_id == target_id if target_id else DreamDecision.target_id.is_(None),
        DreamDecision.memory_hash == row_hash,
        DreamDecision.status.in_([PENDING, APPLIED, REJECTED, UNDONE]),
    )
    return session.scalar(statement.limit(1)) is not None


def needs_review(proposal: Proposal) -> bool:
    if proposal.action not in {"supersede", "expire"} or memory_type(proposal.row) not in CURATED_TYPES:
        return False
    target = proposal.target or {}
    return memory_type(target) not in CURATED_TYPES and field_of(target, "attributed_to") != "user"


def record(
    proposal: Proposal,
    *,
    auto: bool,
    min_confidence: float,
    run_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    decided_by: str = "auto",
) -> DreamDecision | None:
    """Store a proposal, and apply it when it qualifies. Return None if it is not new."""
    row, target = proposal.row, proposal.target
    with _apply_lock:
        with db.SessionLocal() as session:
            target_id = str(target["id"]) if target else None
            if _seen_before(session, proposal.action, str(row["id"]), target_id, _hash(row)):
                return None
            decision = DreamDecision(
                run_id=run_id,
                user_id=str(row.get("user_id") or ""),
                bucket=str(row.get("agent_id") or ""),
                action=proposal.action,
                memory_id=str(row["id"]),
                target_id=target_id,
                status=PENDING,
                reason=proposal.reason,
                confidence=proposal.confidence,
                memory_hash=_hash(row),
                target_hash=_hash(target),
                details=details or {},
            )
            session.add(decision)
            session.commit()
        if auto and proposal.confidence >= min_confidence and not needs_review(proposal):
            try:
                return apply(decision.id, decided_by=decided_by)
            except Conflict:
                logging.info("Dream decision %s no longer applies", decision.id)
        return decision


def _load(session: Any, decision_id: uuid.UUID) -> DreamDecision:
    decision = session.get(DreamDecision, decision_id)
    if decision is None:
        raise LookupError("Dream decision not found")
    return decision


def _check_pair(decision: DreamDecision, row: dict[str, Any], target: dict[str, Any] | None) -> None:
    if target is None or _hash(target) != decision.target_hash:
        raise Conflict("The replacing memory was changed or deleted")
    if target.get("user_id") != row.get("user_id"):
        raise Conflict("The two memories belong to different users")
    if decision.action != "merge" and effective_date(target) <= effective_date(row):
        raise Conflict("The replacing memory is not newer")
    _, current = Resolver(get_memory_row).resolve(target)
    if current["id"] == row["id"]:
        raise Conflict("The replacing memory was itself replaced by this one")
    if is_expired(target) and field_of(target, "expiration_source") != "dream":
        raise Conflict("The replacing memory has expired")


def _changes(decision: DreamDecision, row: dict[str, Any], target: dict[str, Any] | None) -> dict[str, Any]:
    """Return the payload changes for a decision, and note in it what undo must restore."""
    if decision.action in {"supersede", "merge"}:
        state = SUPERSEDED if decision.action == "supersede" else MERGED
        return {"lifecycle_state": state, "replaced_by": target["id"], "lifecycle_at": _now()}
    if decision.action == "correct":
        kept = [item for item in field_of(row, "corrections") or [] if item.get("by") != target["id"]]
        return {"corrections": [*kept, {"by": target["id"], "note": decision.reason, "at": _now()}]}
    if row.get("expiration_date"):
        raise Conflict("The memory already has an expiry date")
    return {"expiration_date": decision.details["expiration_date"], "expiration_source": "dream"}


def apply(decision_id: uuid.UUID, *, decided_by: str = "user") -> DreamDecision:
    """Mark the memory. If the stored memories changed meanwhile, close the decision instead."""
    with _apply_lock, db.SessionLocal() as session:
        decision = _load(session, decision_id)
        if decision.status == APPLIED:
            return decision
        if decision.status != PENDING:
            raise ValueError(f"A decision that is {decision.status} cannot be applied")
        try:
            row = get_memory_row(decision.memory_id)
            if row is None or _hash(row) != decision.memory_hash:
                raise Conflict("The memory was changed or deleted")
            if is_pinned(row):
                raise Conflict("The memory is pinned")
            state, _ = Resolver(get_memory_row).resolve(row)
            if state != ACTIVE:
                raise Conflict(f"The memory is already {state}")
            target = get_memory_row(decision.target_id) if decision.target_id else None
            if decision.action != "expire":
                _check_pair(decision, row, target)
            changes = _changes(decision, row, target)
        except Conflict as error:
            decision.status, decision.decided_at = STALE, datetime.now(timezone.utc)
            decision.details = {**decision.details, "conflict": str(error)}
            session.commit()
            raise
        if decision.action == "merge" and effective_date(row) > effective_date(target):
            # The fuller memory is older, and its fact was just stated again.
            decision.details = {**decision.details, "target_confirmed_at": field_of(target, "last_confirmed_at")}
            patch_memory_payload(target["id"], {"last_confirmed_at": effective_date(row).isoformat()})
        patch_memory_payload(decision.memory_id, changes)
        decision.status, decision.decided_at, decision.decided_by = APPLIED, datetime.now(timezone.utc), decided_by
        session.commit()
        return decision


def reject(decision_id: uuid.UUID) -> DreamDecision:
    with _apply_lock, db.SessionLocal() as session:
        decision = _load(session, decision_id)
        if decision.status != PENDING:
            raise ValueError(f"A decision that is {decision.status} cannot be rejected")
        decision.status, decision.decided_at, decision.decided_by = REJECTED, datetime.now(timezone.utc), "user"
        session.commit()
        return decision


def undo(decision_id: uuid.UUID) -> DreamDecision:
    """Take back an applied change. It is not proposed again unless the text changes."""
    with _apply_lock, db.SessionLocal() as session:
        decision = _load(session, decision_id)
        if decision.status != APPLIED:
            raise ValueError(f"A decision that is {decision.status} cannot be undone")
        row = get_memory_row(decision.memory_id)
        if row is not None:
            if decision.action in {"supersede", "merge"}:
                if field_of(row, "replaced_by") == decision.target_id:
                    patch_memory_payload(decision.memory_id, dict.fromkeys(LINK_KEYS))
                if "target_confirmed_at" in decision.details and get_memory_row(decision.target_id):
                    patch_memory_payload(
                        decision.target_id, {"last_confirmed_at": decision.details["target_confirmed_at"]}
                    )
            elif decision.action == "correct":
                kept = [item for item in field_of(row, "corrections") or [] if item.get("by") != decision.target_id]
                patch_memory_payload(decision.memory_id, {"corrections": kept or None})
            elif decision.action == "synthesize":
                # The pattern was generated from memories that were never changed.
                get_memory_instance().delete(memory_id=decision.memory_id)
            elif field_of(row, "expiration_source") == "dream":
                patch_memory_payload(decision.memory_id, {"expiration_date": None, "expiration_source": None})
        decision.status, decision.decided_at, decision.decided_by = UNDONE, datetime.now(timezone.utc), "user"
        session.commit()
        return decision


def expiry_details(row: dict[str, Any], days: int) -> dict[str, str]:
    return {"expiration_date": (effective_date(row) + timedelta(days=days)).date().isoformat()}


def _close(decision: DreamDecision, why: str) -> None:
    decision.status = STALE
    decision.details = {**decision.details, "conflict": why}


def forget(memory_ids: list[str]) -> None:
    """Settle decisions about deleted memories, and drop every text that may quote them."""
    with _apply_lock, db.SessionLocal() as session:
        rows = session.scalars(
            select(DreamDecision).where(
                or_(DreamDecision.memory_id.in_(memory_ids), DreamDecision.target_id.in_(memory_ids))
            )
        )
        for decision in rows.all():
            decision.reason = ""
            row = get_memory_row(decision.memory_id) if decision.memory_id not in memory_ids else None
            if row is not None and decision.action == "correct" and decision.status == APPLIED:
                kept = [item for item in field_of(row, "corrections") or [] if item.get("by") != decision.target_id]
                patch_memory_payload(decision.memory_id, {"corrections": kept or None})
            successor = field_of(row, "replaced_by") if row is not None else None
            if decision.status == APPLIED and decision.action in {"supersede", "merge"} and successor:
                decision.target_id = successor  # The older memory moved on to the next version.
            elif decision.status in {PENDING, APPLIED}:
                _close(decision, "A memory was deleted")
        session.commit()


def close_for_edit(memory_id: str) -> None:
    """The text of a memory was edited, so decisions about the previous text no longer describe it."""
    with _apply_lock, db.SessionLocal() as session:
        about = or_(
            (DreamDecision.memory_id == memory_id) & DreamDecision.status.in_([PENDING, APPLIED]),
            (DreamDecision.target_id == memory_id) & (DreamDecision.status == PENDING),
        )
        for decision in session.scalars(select(DreamDecision).where(about)).all():
            _close(decision, "The text of a memory was edited")
        session.commit()
