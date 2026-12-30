"""Decide when memories are judged: right after they are stored, in a sweep, or in a backfill.

One memory is judged against older memories of the same bucket that look similar.
The time of a request is never spent on this; clients get their answer first.
"""

import json
import logging
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

import db
from dream import judge, synthesis
from dream.config import DreamConfig, load_config, save_config
from dream.decisions import (
    APPLIED,
    PENDING,
    STALE,
    close_for_edit,
    effective_date,
    expiry_details,
    forget,
    is_managed,
    is_pinned,
    record,
)
from memory_lifecycle import (
    ACTIVE,
    INACTIVE_STATES,
    Resolver,
    field_of,
    is_expired,
    is_shared,
)
from memory_store import (
    LINK_KEYS,
    get_memory_row,
    list_memory_rows,
    parse_timestamp,
    patch_memory_payload,
    serialize_memory,
)
from models import DreamCheck, DreamDecision, DreamRun
from server_state import get_current_config, get_memory_instance
from sqlalchemy import delete, select, text

from mem0.utils.factory import LlmFactory

MAX_ATTEMPTS = 4
SWEEP_BATCH = 200
SETTLE_TIME = timedelta(minutes=2)
ADVISORY_LOCK = 7_163_002  # Any constant works, as long as every server process uses the same one.
MAX_FAILURES_IN_A_ROW = 15

_llm_cache: tuple[str, Any] = ("", None)
_queue = ThreadPoolExecutor(max_workers=2, thread_name_prefix="dream")
_run_lock = threading.Lock()
_next_sweep: datetime | None = None


class Busy(RuntimeError):
    """Another run is active; only one may change memories at a time."""


def dream_llm(config: DreamConfig) -> Any:
    """Return the server's own model, with room to reason and no randomness."""
    global _llm_cache
    settings = get_current_config()["llm"]
    options = {**settings.get("config", {}), "temperature": 0.0, "max_tokens": config.max_output_tokens}
    key = json.dumps([settings["provider"], options], sort_keys=True, default=str)
    if _llm_cache[0] != key:
        _llm_cache = (key, LlmFactory.create(settings["provider"], options))
    return _llm_cache[1]


# --- One memory ------------------------------------------------------------------


def find_older(row: dict[str, Any], config: DreamConfig) -> list[dict[str, Any]]:
    """Return similar, older, still active memories of the same bucket, most similar first."""
    memory = get_memory_instance()
    vector = memory.embedding_model.embed(row["memory"], "add")
    entity = {key: row[key] for key in ("user_id", "agent_id", "run_id") if row.get(key)}
    # Newer and replaced memories are dropped below, so read more than are needed.
    hits = memory.vector_store.search(
        query=row["memory"], vectors=vector, top_k=config.candidate_limit * 6, filters=entity
    )
    resolver = Resolver(get_memory_row)
    packet = field_of(row, "capture_packet_id")
    found = []
    for hit in hits:
        older = serialize_memory(hit)
        if (
            (hit.score or 0) < config.candidate_floor
            or older["id"] == row["id"]
            or any(older.get(key) != row.get(key) for key in ("user_id", "agent_id", "run_id"))
            or not is_managed(older)
            or is_pinned(older)
            or is_expired(older)
            or (packet and field_of(older, "capture_packet_id") == packet)
            or effective_date(older) >= effective_date(row)
            or resolver.resolve(older)[0] != ACTIVE
        ):
            continue
        found.append(older)
        if len(found) == config.candidate_limit:
            break
    return found


def _mark_checked(memory_id: str, row: dict[str, Any], outcome: str) -> None:
    with db.SessionLocal() as session:
        check = session.get(DreamCheck, memory_id)
        text_hash = str(row.get("hash") or "")
        attempts = check.attempts + 1 if check and check.text_hash == text_hash else 1
        session.merge(
            DreamCheck(
                memory_id=memory_id,
                text_hash=text_hash,
                outcome=outcome,
                attempts=attempts,
                checked_at=datetime.now(timezone.utc),
            )
        )
        session.commit()


def _apply_named_supersessions(row: dict[str, Any], run_id: uuid.UUID | None) -> int:
    """Honor ``metadata.supersedes``: the client says itself what the memory replaces."""
    named = field_of(row, "supersedes")
    count = 0
    for old_id in named if isinstance(named, list) else []:
        old = get_memory_row(str(old_id))
        if old is None or old["id"] == row["id"] or not (is_shared(row) or old["agent_id"] == row["agent_id"]):
            continue
        change = judge.Proposal("supersede", old, row, 1.0, "Named in metadata.supersedes")
        decision = record(change, auto=True, min_confidence=0, run_id=run_id, decided_by="client")
        count += decision is not None and decision.status == APPLIED
    return count


def process(
    memory_id: str, config: DreamConfig, *, auto: bool | None = None, run_id: uuid.UUID | None = None
) -> Counter:
    """Judge one memory. Return counters; a model failure is recorded and retried by a later sweep."""
    row = get_memory_row(memory_id)
    if row is None:
        return Counter(missing=1)
    if not is_managed(row) or is_expired(row) or Resolver(get_memory_row).resolve(row)[0] != ACTIVE:
        _mark_checked(memory_id, row, "skipped")
        return Counter(skipped=1)
    auto = config.mode == "auto" if auto is None else auto
    result: Counter = Counter()
    try:
        named = _apply_named_supersessions(row, run_id)
        result.update({"supersede": named, "applied": named})
        for proposal in judge.propose(dream_llm(config), row, find_older(row, config), second_look=config.second_look):
            if not getattr(config, proposal.action) or is_pinned(proposal.row):
                continue
            if proposal.action == "expire" and row.get("expiration_date"):
                continue
            details = expiry_details(row, config.volatile_days) if proposal.action == "expire" else None
            decision = record(proposal, auto=auto, min_confidence=config.min_confidence, run_id=run_id, details=details)
            if decision is not None:
                result[proposal.action] += 1
                result["applied" if decision.status == APPLIED else "review"] += 1
    except Exception:
        logging.exception("Dream could not judge memory %s", memory_id)
        _mark_checked(memory_id, row, "failed")
        return Counter(failed=1)
    _mark_checked(memory_id, row, "judged")
    result["judged"] += 1
    return +result


def _judge_new(memory_id: str) -> None:
    try:
        config = load_config()
        if config.mode != "off":
            process(memory_id, config)
    except Exception:
        # The sweep finds it again, because no check was recorded.
        logging.exception("Dream could not process new memory %s", memory_id)


def judge_later(memory_ids: list[str]) -> None:
    """Queue new memories. This must never fail or delay the request that stored them."""
    for memory_id in memory_ids:
        try:
            _queue.submit(_judge_new, memory_id)
        except RuntimeError:
            logging.info("Dream leaves memory %s to the next sweep: the server is stopping", memory_id)


def after_update(memory_id: str, previous_hash: str | None, *, expiry_set: bool = False) -> None:
    """A person or agent edited a memory: the new text is current, and old marks no longer apply."""
    row = get_memory_row(memory_id)
    if row is None:
        return
    changes: dict[str, Any] = {}
    if expiry_set and field_of(row, "expiration_source"):
        changes["expiration_source"] = None
    if row.get("hash") != previous_hash:
        changes.update(dict.fromkeys((*LINK_KEYS, "corrections")))
        changes["last_confirmed_at"] = datetime.now(timezone.utc).isoformat()
        if field_of(row, "expiration_source") == "dream" and not expiry_set:
            changes.update({"expiration_date": None, "expiration_source": None})
    if changes:
        patch_memory_payload(memory_id, changes)
    if row.get("hash") != previous_hash:
        close_for_edit(memory_id)
        judge_later([memory_id])


# --- Runs --------------------------------------------------------------------------


@contextmanager
def _exclusive() -> Iterator[None]:
    """Hold the right to run, in this process and across server processes."""
    if not _run_lock.acquire(blocking=False):
        raise Busy("A Dream run is already active")
    connection = None
    try:
        if db.engine.dialect.name == "postgresql":
            connection = db.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
            if not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": ADVISORY_LOCK}):
                raise Busy("A Dream run is already active in another server process")
        # Nobody else holds the lock, so a run that is still marked active died with its process.
        with db.SessionLocal() as session:
            for run in session.scalars(select(DreamRun).where(DreamRun.status.in_(["running", "cancelling"]))):
                run.status, run.finished_at = "interrupted", datetime.now(timezone.utc)
            session.commit()
        yield
    finally:
        if connection is not None:
            connection.invalidate()  # Closing the session also releases the advisory lock.
            connection.close()
        _run_lock.release()


def _open_run(kind: str, scope: dict[str, Any], total: int = 0) -> uuid.UUID:
    with db.SessionLocal() as session:
        run = DreamRun(kind=kind, scope=scope, stats={"total": total, "done": 0})
        session.add(run)
        session.commit()
        return run.id


def _update_run(run_id: uuid.UUID, stats: dict[str, Any], status: str | None = None, error: str | None = None) -> bool:
    """Save progress. Return False when the run should stop."""
    with db.SessionLocal() as session:
        run = session.get(DreamRun, run_id)
        run.stats = {**run.stats, **stats}
        keep_going = run.status == "running"
        if status:
            run.status = "cancelled" if run.status == "cancelling" else status
            run.error, run.finished_at = error, datetime.now(timezone.utc)
        session.commit()
        return keep_going


def _judge_all(run_id: uuid.UUID, memory_ids: list[str], config: DreamConfig, auto: bool | None) -> None:
    totals: Counter = Counter()
    done, failures, saved, error = 0, 0, time.monotonic(), None
    halt, counting = threading.Event(), threading.Lock()

    def work(memory_id: str) -> Counter | None:
        # The workers count the failures themselves. The thread that collects the results can
        # fall behind, and would then let many more calls to a broken model start.
        nonlocal failures, error
        if halt.is_set():
            return None
        try:
            outcome = process(memory_id, config, auto=auto, run_id=run_id)
        except Exception:
            logging.exception("Dream could not save the check of a memory")
            outcome = Counter(failed=1)
        with counting:
            failures = failures + 1 if outcome["failed"] else 0
            if failures >= MAX_FAILURES_IN_A_ROW and not halt.is_set():
                error = f"Stopped after {failures} failures in a row. Check the LLM and embedder settings."
                halt.set()
        return outcome

    pool = ThreadPoolExecutor(max_workers=config.concurrency, thread_name_prefix="dream-run")
    try:
        for future in as_completed([pool.submit(work, memory_id) for memory_id in memory_ids]):
            outcome = future.result()
            if outcome is None:
                continue
            done += 1
            totals.update(outcome)
            if time.monotonic() - saved > 3:
                saved = time.monotonic()
                if not _update_run(run_id, {**totals, "done": done}):
                    halt.set()
    finally:
        halt.set()
        pool.shutdown(wait=True, cancel_futures=True)
    _update_run(run_id, {**totals, "done": done}, "failed" if error else "succeeded", error)


def _all_rows(user_id: str | None = None, bucket: str | None = None) -> list[dict[str, Any]]:
    filters = {key: value for key, value in (("user_id", user_id), ("agent_id", bucket)) if value}
    return [serialize_memory(row) for row in list_memory_rows(None, filters or None)]


def unchecked(rows: list[dict[str, Any]], *, retry_failed: bool = True) -> list[dict[str, Any]]:
    """Return active memories whose current text was not judged yet, oldest first."""
    with db.SessionLocal() as session:
        checks = {check.memory_id: check for check in session.scalars(select(DreamCheck))}
    resolver = Resolver({row["id"]: row for row in rows}.get)

    def waiting(row: dict[str, Any]) -> bool:
        check = checks.get(row["id"])
        if check is None or check.text_hash != str(row.get("hash") or ""):
            return True
        return retry_failed and check.outcome == "failed" and check.attempts < MAX_ATTEMPTS

    return sorted(
        (
            row
            for row in rows
            if waiting(row) and is_managed(row) and not is_expired(row) and resolver.resolve(row)[0] == ACTIVE
        ),
        key=effective_date,
    )


def _in_background(work: Callable[[uuid.UUID], None], kind: str, scope: dict[str, Any], total: int) -> uuid.UUID:
    """Take the run lock now, so a second request is refused, and do the work in a thread."""
    guard = _exclusive()
    guard.__enter__()
    try:
        run_id = _open_run(kind, scope, total)
    except BaseException:
        guard.__exit__(None, None, None)
        raise

    def target() -> None:
        try:
            work(run_id)
        except Exception as error:
            logging.exception("Dream run %s failed", run_id)
            _update_run(run_id, {}, "failed", type(error).__name__)
        finally:
            guard.__exit__(None, None, None)

    threading.Thread(target=target, name=f"dream-{kind}", daemon=True).start()
    return run_id


def start_backfill(
    *, user_id: str | None = None, bucket: str | None = None, limit: int | None = None, auto: bool | None = None
) -> uuid.UUID:
    """Judge stored memories that were never judged. A cancelled or interrupted run can simply be started again."""
    config = load_config()
    memory_ids = [row["id"] for row in unchecked(_all_rows(user_id, bucket))][:limit]
    scope = {
        "user_id": user_id,
        "bucket": bucket,
        "limit": limit,
        "auto": config.mode == "auto" if auto is None else auto,
    }
    return _in_background(
        lambda run_id: _judge_all(run_id, memory_ids, config, auto), "backfill", scope, len(memory_ids)
    )


def cancel(run_id: uuid.UUID) -> None:
    with db.SessionLocal() as session:
        run = session.get(DreamRun, run_id)
        if run is None:
            raise LookupError("Dream run not found")
        if run.status != "running":
            raise ValueError(f"A run that is {run.status} cannot be cancelled")
        run.status = "cancelling"
        session.commit()


# --- Sweep -------------------------------------------------------------------------


def maintain(rows: list[dict[str, Any]]) -> Counter:
    """Repair what no single request can see, without calling a model."""
    result: Counter = Counter()
    by_id = {row["id"]: row for row in rows}
    resolver = Resolver(by_id.get)
    lapsed = [
        row["id"]
        for row in rows
        if field_of(row, "lifecycle_state") in INACTIVE_STATES and resolver.resolve(row)[0] == ACTIVE
    ]
    for memory_id in lapsed:
        row = get_memory_row(memory_id)
        if row is not None and Resolver(get_memory_row).resolve(row)[0] == ACTIVE:
            patch_memory_payload(memory_id, dict.fromkeys(LINK_KEYS))
            result["restored"] += 1
    with db.SessionLocal() as session:
        for decision in session.scalars(select(DreamDecision).where(DreamDecision.status == APPLIED)):
            if decision.memory_id in lapsed and decision.action in {"supersede", "merge"}:
                decision.status = STALE
                decision.details = {**decision.details, "conflict": "The replacing memory is gone"}
        for decision in session.scalars(select(DreamDecision).where(DreamDecision.status == PENDING)):
            row = by_id.get(decision.memory_id)
            target = by_id.get(decision.target_id) if decision.target_id else None
            unchanged = (
                row is not None
                and str(row["hash"] or "") == decision.memory_hash
                and (
                    decision.target_id is None
                    or (target is not None and str(target["hash"] or "") == decision.target_hash)
                )
            )
            if not unchanged or resolver.resolve(row)[0] != ACTIVE:
                decision.status = STALE
                decision.details = {**decision.details, "conflict": "A memory was changed or deleted"}
                result["stale"] += 1
        session.commit()
        named = session.execute(
            select(DreamDecision.memory_id, DreamDecision.target_id).where(DreamDecision.reason != "")
        )
        deleted = {memory_id for pair in named for memory_id in pair if memory_id and memory_id not in by_id}
        checked = session.scalars(select(DreamCheck.memory_id)).all()
        orphans = [memory_id for memory_id in checked if memory_id not in by_id]
        for start in range(0, len(orphans), 500):
            session.execute(delete(DreamCheck).where(DreamCheck.memory_id.in_(orphans[start : start + 500])))
        session.commit()
    # A memory stored after the listing was read is not deleted, only unknown here.
    really_deleted = [memory_id for memory_id in deleted if get_memory_row(memory_id) is None]
    if really_deleted:
        forget(really_deleted)
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    for proposal in synthesis.outdated_patterns(rows):
        if record(proposal, auto=True, min_confidence=0, details={"expiration_date": yesterday}):
            result["patterns_expired"] += 1
    return result


def _synthesize_all(
    run_id: uuid.UUID, keys: list[tuple[str, str]], rows: list[dict[str, Any]], config: DreamConfig
) -> None:
    written, failed = 0, 0
    for done, (user_id, bucket) in enumerate(keys, start=1):
        members = [row for row in rows if (str(row["user_id"] or ""), str(row["agent_id"] or "")) == (user_id, bucket)]
        try:
            written += len(synthesis.synthesize(dream_llm(config), members, config, run_id))
        except Exception:
            logging.exception("Dream synthesis failed for bucket %s", bucket)
            failed += 1
        if not _update_run(run_id, {"done": done, "patterns": written, "failed": failed}):
            break
    all_failed = bool(keys) and failed == len(keys)
    _update_run(run_id, {}, "failed" if all_failed else "succeeded", "Every bucket failed" if all_failed else None)


def start_synthesis(*, user_id: str, bucket: str) -> uuid.UUID:
    """Synthesize one bucket now from all its memories, whatever its schedule says."""
    config = load_config()
    if not config.synthesis.enabled:
        raise ValueError("Synthesis is turned off")
    # Only scheduled runs leave out the memories stored before synthesis was turned on.
    config = config.model_copy(update={"synthesis": config.synthesis.model_copy(update={"since": None})})
    rows = _all_rows(user_id, bucket)
    return _in_background(
        lambda run_id: _synthesize_all(run_id, [(user_id, bucket)], rows, config),
        "synthesis",
        {"buckets": [[user_id, bucket]]},
        1,
    )


def sweep() -> dict[str, int]:
    """Judge new memories that were missed, repair marks, and synthesize where it is due."""
    config = load_config()
    if config.mode == "off":
        return {}
    with _exclusive():
        rows = _all_rows()
        result = maintain(rows)
        settled = datetime.now(timezone.utc) - SETTLE_TIME
        since = parse_timestamp(config.since) or settled
        missed = [row["id"] for row in unchecked(rows) if since <= effective_date(row) <= settled][:SWEEP_BATCH]
        if missed:
            _judge_all(_open_run("sweep", {}, len(missed)), missed, config, None)
            result["judged"] = len(missed)
        if config.synthesis.enabled:
            with db.SessionLocal() as session:
                due = synthesis.due_buckets(rows, config, synthesis.last_synthesis(session))
            if due:
                run_id = _open_run("synthesis", {"buckets": [list(key) for key in due]}, len(due))
                _synthesize_all(run_id, due, _all_rows(), config)
                result["synthesized"] = len(due)
        return dict(result)


def next_sweep_at() -> datetime | None:
    return _next_sweep


def _schedule() -> None:
    global _next_sweep
    _next_sweep = datetime.now(timezone.utc) + SETTLE_TIME
    while True:
        time.sleep(30)
        if datetime.now(timezone.utc) < _next_sweep:
            continue
        minutes = 60
        try:
            config = load_config()
            minutes = config.sweep_minutes
            sweep()
        except Busy:
            minutes = 5
        except Exception:
            logging.exception("Dream sweep failed")
        _next_sweep = datetime.now(timezone.utc) + timedelta(minutes=minutes)


def start_scheduler() -> None:
    """Start the sweep thread, and set the boundary between new memories and history."""
    try:
        if load_config().since is None:
            save_config({})
    except Exception:
        logging.exception("Dream is not started: its settings could not be read. Did the migrations run?")
        return
    threading.Thread(target=_schedule, name="dream-scheduler", daemon=True).start()


def stop() -> None:
    """Drop queued work so that the server can exit at once. The next sweep picks it up again."""
    _queue.shutdown(wait=False, cancel_futures=True)
