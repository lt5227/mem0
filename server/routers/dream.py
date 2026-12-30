"""Settings, review queue, activity and runs of Dream."""

import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Literal

from auth import require_admin, verify_auth
from db import get_db
from dream import decisions, runner, synthesis
from dream.config import DreamConfig, load_config, save_config
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from memory_lifecycle import ACTIVE, Resolver, field_of, is_expired, label
from memory_store import (
    get_memory_row,
    list_memory_rows,
    older_versions,
    serialize_memory,
)
from models import DreamCheck, DreamDecision, DreamRun
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

# Decisions, statistics and runs span every user, so they need an admin, like the exports.
router = APIRouter(prefix="/v1/dream", tags=["dream"], dependencies=[Depends(verify_auth)])
ADMIN = [Depends(require_admin)]

Action = Literal["supersede", "merge", "correct", "expire", "synthesize"]
Status = Literal["pending", "applied", "rejected", "undone", "stale"]
BULK_LIMIT = 200


class RunRequest(BaseModel):
    kind: Literal["backfill", "sweep", "synthesis"] = "backfill"
    user_id: str | None = Field(None, description="Limit the run to one user.")
    bucket: str | None = Field(None, description="Limit the run to one agent_id bucket, such as project:my-app.")
    limit: int | None = Field(None, ge=1, le=100_000, description="Judge at most this many memories.")
    auto: bool | None = Field(None, description="Backfill only: override the configured mode for this run.")


class BulkRequest(BaseModel):
    operation: Literal["apply", "reject", "undo"]
    ids: list[uuid.UUID] | None = Field(None, max_length=BULK_LIMIT)
    action: Action | None = None
    bucket: str | None = None
    run_id: uuid.UUID | None = None
    min_confidence: float = Field(0, ge=0, le=1)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except runner.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except decisions.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _brief(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "memory": row["memory"],
        "type": decisions.memory_type(row),
        "created_at": row["created_at"],
    }


def _decision(item: DreamDecision, rows: dict[str, dict[str, Any] | None] | None = None) -> dict[str, Any]:
    keys = (
        "id",
        "run_id",
        "user_id",
        "bucket",
        "action",
        "status",
        "reason",
        "confidence",
        "details",
        "created_at",
        "decided_at",
        "decided_by",
        "memory_id",
        "target_id",
    )
    result = {key: getattr(item, key) for key in keys}
    if rows is not None:
        result["memory"] = _brief(rows.get(item.memory_id))
        result["target"] = _brief(rows.get(item.target_id)) if item.target_id else None
    return result


def _with_text(items: list[DreamDecision]) -> list[dict[str, Any]]:
    ids = {memory_id for item in items for memory_id in (item.memory_id, item.target_id) if memory_id}
    rows = {memory_id: get_memory_row(memory_id) for memory_id in ids}
    return [_decision(item, rows) for item in items]


def _run(run: DreamRun) -> dict[str, Any]:
    keys = ("id", "kind", "status", "scope", "stats", "error", "started_at", "finished_at")
    return {key: getattr(run, key) for key in keys}


@router.get("/config")
def get_config() -> DreamConfig:
    return load_config()


@router.patch("/config", dependencies=ADMIN)
def update_config(changes: dict[str, Any]) -> DreamConfig:
    try:
        return save_config(changes)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in exc.errors())
        raise HTTPException(400, problems) from exc


@router.get("/stats", dependencies=ADMIN)
def stats(user_id: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = [serialize_memory(row) for row in list_memory_rows(None, {"user_id": user_id} if user_id else None)]
    resolver = Resolver({row["id"]: row for row in rows}.get)
    totals: Counter = Counter()
    buckets: dict[str, Counter] = {}
    waiting = {row["id"] for row in runner.unchecked(rows, retry_failed=False)}
    for row in rows:
        state, _ = resolver.resolve(row)
        kind = "expired" if state == ACTIVE and is_expired(row) else state
        counts = [totals, buckets.setdefault(str(row["agent_id"] or ""), Counter())]
        for count in counts:
            count["total"] += 1
            count[kind] += 1
            count["corrected"] += kind == ACTIVE and bool(resolver.corrections(row))
            count["synthesized"] += kind == ACTIVE and field_of(row, "synthesized") is True
            count["unchecked"] += row["id"] in waiting
    by_status = select(DreamDecision.status, DreamDecision.action, func.count()).group_by(
        DreamDecision.status, DreamDecision.action
    )
    counted: dict[str, dict[str, int]] = {}
    for status, action, number in db.execute(by_status):
        counted.setdefault(status, {})[action] = number
    last_run = db.scalar(select(DreamRun).order_by(DreamRun.started_at.desc()).limit(1))
    running = db.scalar(select(DreamRun).where(DreamRun.status.in_(["running", "cancelling"])).limit(1))
    names = ("total", ACTIVE, "superseded", "merged", "expired", "corrected", "synthesized", "unchecked")
    return {
        **{name: totals[name] for name in names},
        "pending": sum(counted.get(decisions.PENDING, {}).values()),
        "decisions": counted,
        "failed_checks": db.scalar(select(func.count()).select_from(DreamCheck).where(DreamCheck.outcome == "failed")),
        "buckets": [
            {"bucket": bucket, **{name: count[name] for name in names}}
            for bucket, count in sorted(buckets.items(), key=lambda item: -item[1]["total"])
        ],
        "running": _run(running) if running else None,
        "last_run_at": last_run.started_at if last_run else None,
        "next_run_at": runner.next_sweep_at(),
    }


@router.get("/decisions", dependencies=ADMIN)
def list_decisions(
    status: Status | None = None,
    action: Action | None = None,
    bucket: str | None = None,
    run_id: uuid.UUID | None = None,
    memory_id: str | None = None,
    since: datetime | None = None,
    settled: bool = Query(False, description="Leave out decisions that still wait for review."),
    limit: int = Query(25, ge=1, le=BULK_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List decisions, newest first. ``status=pending`` is the review queue, ``settled=true`` the activity log."""
    conditions = [
        column == value
        for column, value in (
            (DreamDecision.status, status),
            (DreamDecision.action, action),
            (DreamDecision.bucket, bucket),
            (DreamDecision.run_id, run_id),
        )
        if value is not None
    ]
    if memory_id:
        conditions.append((DreamDecision.memory_id == memory_id) | (DreamDecision.target_id == memory_id))
    if settled:
        conditions.append(DreamDecision.status != decisions.PENDING)
    if since:
        conditions.append(DreamDecision.created_at >= since)
    newest = func.coalesce(DreamDecision.decided_at, DreamDecision.created_at).desc()
    items = db.scalars(select(DreamDecision).where(*conditions).order_by(newest).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(DreamDecision).where(*conditions))
    return {"items": _with_text(items), "total": total}


OPERATIONS = {"apply": decisions.apply, "reject": decisions.reject, "undo": decisions.undo}
SOURCE_STATUS = {"apply": decisions.PENDING, "reject": decisions.PENDING, "undo": decisions.APPLIED}


@router.post("/decisions/bulk", dependencies=ADMIN)
def decide_many(body: BulkRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Decide up to 200 at once, by ID or by filter. Call again while ``remaining`` is above zero."""
    conditions = [
        DreamDecision.status == SOURCE_STATUS[body.operation],
        DreamDecision.confidence >= body.min_confidence,
    ]
    for column, value in (
        (DreamDecision.action, body.action),
        (DreamDecision.bucket, body.bucket),
        (DreamDecision.run_id, body.run_id),
    ):
        if value is not None:
            conditions.append(column == value)
    if body.ids is not None:
        conditions.append(DreamDecision.id.in_(body.ids))
    elif not any([body.action, body.bucket, body.run_id]):
        raise HTTPException(400, "Name decisions by ids, or narrow them by action, bucket or run_id")
    # Oldest first when applying, so that chains of versions build up in order; the reverse to undo.
    order = DreamDecision.created_at.desc() if body.operation == "undo" else DreamDecision.created_at
    ids = db.scalars(select(DreamDecision.id).where(*conditions).order_by(order).limit(BULK_LIMIT)).all()
    db.rollback()
    done, conflicts = 0, 0
    for decision_id in ids:
        try:
            OPERATIONS[body.operation](decision_id)
            done += 1
        except (ValueError, LookupError):
            conflicts += 1
    remaining = db.scalar(select(func.count()).select_from(DreamDecision).where(*conditions))
    return {"done": done, "conflicts": conflicts, "remaining": remaining}


@router.post("/decisions/{decision_id}/{operation}", dependencies=ADMIN)
def decide(decision_id: uuid.UUID, operation: Literal["apply", "reject", "undo"]) -> dict[str, Any]:
    with _errors():
        return _with_text([OPERATIONS[operation](decision_id)])[0]


@router.get("/runs", dependencies=ADMIN)
def list_runs(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)) -> dict[str, Any]:
    return {
        "items": [_run(run) for run in db.scalars(select(DreamRun).order_by(DreamRun.started_at.desc()).limit(limit))]
    }


@router.get("/runs/{run_id}", dependencies=ADMIN)
def get_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(DreamRun, run_id)
    if run is None:
        raise HTTPException(404, "Dream run not found")
    return _run(run)


@router.post("/runs", status_code=202, dependencies=ADMIN)
def start_run(body: RunRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    with _errors():
        if load_config().mode == "off":
            raise ValueError("Dream is turned off")
        if body.kind == "sweep":
            background_tasks.add_task(_sweep_now)
            return {"message": "Sweep started"}
        if body.kind == "synthesis":
            if not body.user_id or body.bucket is None:
                raise ValueError("Synthesis needs user_id and bucket")
            run_id = runner.start_synthesis(user_id=body.user_id, bucket=body.bucket)
        else:
            run_id = runner.start_backfill(user_id=body.user_id, bucket=body.bucket, limit=body.limit, auto=body.auto)
        return {"message": "Run started", "run_id": run_id}


def _sweep_now() -> None:
    try:
        runner.sweep()
    except runner.Busy:
        pass  # The active run does the same work.


@router.post("/runs/{run_id}/cancel", dependencies=ADMIN)
def cancel_run(run_id: uuid.UUID) -> dict[str, str]:
    with _errors():
        runner.cancel(run_id)
        return {"message": "The run stops after the memories it is judging now"}


@router.get("/memories/{memory_id}")
def get_lifecycle(memory_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Show one memory with its current version, the versions it replaced, its evidence, and why."""
    row = get_memory_row(memory_id)
    if row is None:
        raise HTTPException(404, "Memory not found")
    resolver = Resolver(get_memory_row)
    state, current = resolver.resolve(row)
    about = select(DreamDecision).where((DreamDecision.memory_id == memory_id) | (DreamDecision.target_id == memory_id))
    sources = field_of(row, "source_memory_ids")
    return {
        "memory": label(row, state, current, resolver.corrections(row)),
        "current_version": _brief(current) if current is not row else None,
        "older_versions": [
            {
                **_brief(older),
                "lifecycle_state": field_of(older, "lifecycle_state"),
                "replaced_by": field_of(older, "replaced_by"),
            }
            for older in sorted(older_versions(memory_id), key=lambda item: str(item["created_at"]))
        ],
        "sources": [_brief(get_memory_row(source)) or {"id": source, "memory": None} for source in sources or []],
        "decisions": [_decision(item) for item in db.scalars(about.order_by(DreamDecision.created_at.desc()))],
    }


@router.post("/memories/{memory_id}/preview", dependencies=ADMIN)
def preview(memory_id: str) -> dict[str, Any]:
    """Judge a memory and return the proposals without recording or changing anything."""
    row = get_memory_row(memory_id)
    if row is None:
        raise HTTPException(404, "Memory not found")
    config = load_config()
    older = runner.find_older(row, config)
    try:
        proposals = runner.judge.propose(runner.dream_llm(config), row, older, second_look=config.second_look)
    except Exception as exc:
        raise HTTPException(502, "The configured model did not give a usable answer") from exc
    return {
        "compared_with": [_brief(item) for item in older],
        "proposals": [
            {
                "action": item.action,
                "memory": _brief(item.row),
                "target": _brief(item.target),
                "confidence": item.confidence,
                "reason": item.reason,
            }
            for item in proposals
        ],
    }


@router.get("/patterns", dependencies=ADMIN)
def list_patterns(user_id: str | None = None) -> dict[str, Any]:
    rows = [serialize_memory(row) for row in list_memory_rows(None, {"user_id": user_id} if user_id else None)]
    by_id = {row["id"]: row for row in rows}
    resolver = Resolver(by_id.get)
    patterns = [row for row in synthesis.patterns_of(rows) if resolver.resolve(row)[0] == ACTIVE]
    return {
        "items": [
            {
                **_brief(row),
                "bucket": row["agent_id"],
                "sources": [
                    _brief(by_id.get(item)) or {"id": item, "memory": None}
                    for item in field_of(row, "source_memory_ids") or []
                ],
            }
            for row in sorted(patterns, key=lambda item: str(item["created_at"]), reverse=True)
        ]
    }
