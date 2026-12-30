"""Read rules for memories that a newer or fuller memory has replaced.

A replaced memory keeps its row. Its payload carries the mark, using the field
names of the hosted platform:

    lifecycle_state   "superseded" (outdated) or "merged" (a barer duplicate)
    replaced_by       ID of the memory that replaced it

The mark only counts while the replacement still stands. If the replacement is
deleted, or a caller gave it an expiry date that has passed, the older memory is
returned again.

A memory of which only one statement is outdated stays active and carries notes:

    corrections       [{"by": ID of the newer memory, "note": text, "at": time}]

This module does no I/O of its own; callers supply the lookup.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

ACTIVE = "active"
SUPERSEDED = "superseded"
MERGED = "merged"
INACTIVE_STATES = frozenset({SUPERSEDED, MERGED})

MAX_SHOWN_CORRECTIONS = 3

Row = dict[str, Any]


def field_of(row: Row, name: str) -> Any:
    """Read a payload field from a serialized row, wherever serialization put it."""
    value = row.get(name)
    return value if value is not None else (row.get("metadata") or {}).get(name)


def is_expired(row: Row) -> bool:
    expires = field_of(row, "expiration_date")
    return bool(expires) and str(expires)[:10] < datetime.now(timezone.utc).date().isoformat()


def is_shared(row: Row) -> bool:
    """Whether other sessions and agents of the same user can read this row."""
    return not str(field_of(row, "agent_id") or "").startswith(("private:", "session:"))


def _link(row: Row, explicit: dict[str, str]) -> tuple[str, str] | None:
    """Return (state, replacement ID) recorded for a row, or None."""
    state, target = field_of(row, "lifecycle_state"), field_of(row, "replaced_by")
    if state in INACTIVE_STATES and isinstance(target, str) and target:
        return state, target
    target = explicit.get(str(row.get("id")))
    return (SUPERSEDED, target) if target else None


def _stands(replacement: Row, replaced: Row) -> bool:
    """Whether a replacement may keep an older memory hidden."""
    if field_of(replacement, "user_id") != field_of(replaced, "user_id"):
        return False
    same_bucket = field_of(replacement, "agent_id") == field_of(replaced, "agent_id")
    if not same_bucket and not is_shared(replacement):
        return False
    # Dream expires snapshots such as "120 tests pass". The older snapshot is even
    # staler, so it must not come back when the newer one lapses.
    return not is_expired(replacement) or field_of(replacement, "expiration_source") == "dream"


@dataclass
class Resolver:
    """Find the current version of a memory.

    ``lookup`` returns a serialized row for an ID, or None. ``explicit`` maps old
    IDs to the newer memory whose ``metadata.supersedes`` names them.
    """

    lookup: Callable[[str], Row | None]
    explicit: dict[str, str] = field(default_factory=dict)
    _rows: dict[str, Row | None] = field(default_factory=dict)

    def _get(self, memory_id: str) -> Row | None:
        if memory_id not in self._rows:
            self._rows[memory_id] = self.lookup(memory_id)
        return self._rows[memory_id]

    def resolve(self, row: Row) -> tuple[str, Row]:
        """Return the effective state and the current version (the row itself if active)."""
        state, current, seen = ACTIVE, row, {str(row.get("id"))}
        while link := _link(current, self.explicit):
            replacement = self._get(link[1])
            if replacement is None or not _stands(replacement, current):
                break
            if str(replacement.get("id")) in seen:
                return ACTIVE, row  # A loop has no newest member; hide nothing.
            seen.add(str(replacement.get("id")))
            state = link[0] if state == ACTIVE else state
            current = replacement
        return state, current

    def corrections(self, row: Row) -> list[Row]:
        """Return the newest notes whose source memory still stands."""
        recorded = field_of(row, "corrections")
        notes = []
        for item in recorded if isinstance(recorded, list) else []:
            source = self._get(str(item.get("by"))) if isinstance(item, dict) and item.get("note") else None
            if source is not None and _stands(source, row):
                notes.append(
                    {"id": source["id"], "note": item["note"], "date": str(source.get("created_at") or "")[:10]}
                )
        return sorted(notes, key=lambda note: note["date"])[-MAX_SHOWN_CORRECTIONS:]


def label(row: Row, state: str, current: Row, corrections: list[Row] | None = None) -> Row:
    """Expose the lifecycle fields at the top level, as the hosted platform does."""
    labelled = {**row, "lifecycle_state": state}
    labelled.pop("replaced_by", None)
    if corrections:
        labelled["corrections"] = corrections
    if state != ACTIVE:
        labelled["replaced_by"] = field_of(row, "replaced_by") or current.get("id")
        labelled["current_version_id"] = current.get("id")
    if field_of(row, "synthesized"):
        labelled["synthesized"] = True
    return labelled


def reader_notes(row: Row) -> str:
    """Say in words what the lifecycle fields say, for clients that show only the text."""
    notes = [f"[Correction {item['date']}: {item['note']}] " for item in row.get("corrections") or []]
    if row.get("lifecycle_state") in INACTIVE_STATES:
        word = "Outdated" if row["lifecycle_state"] == SUPERSEDED else "Duplicate"
        notes.insert(0, f"[{word}; current version id={row.get('current_version_id')}] ")
    return "".join(notes)


def apply_read_rules(
    rows: Iterable[Row],
    resolver: Resolver,
    *,
    latest_only: bool,
    include_merged: bool,
    may_return: Callable[[Row], bool] | None = None,
) -> list[Row]:
    """Label rows and hide replaced ones, keeping the order of ``rows``.

    ``may_return`` turns on substitution: a hidden row is replaced by its current
    version if that version passes the check, so a corrected fact is still found
    when only its old wording matched the query.
    """
    result: list[Row] = []
    seen: set[str] = set()

    def emit(row: Row, state: str, current: Row) -> None:
        if str(row.get("id")) not in seen:
            seen.add(str(row.get("id")))
            result.append(label(row, state, current, resolver.corrections(row)))

    rows = list(rows)
    matched = {str(row.get("id")): row for row in rows}
    for row in rows:
        state, current = resolver.resolve(row)
        shown = state == ACTIVE or (state == SUPERSEDED and not latest_only) or (state == MERGED and include_merged)
        if shown:
            emit(row, state, current)
        elif may_return is not None and may_return(current):
            # Take over the rank of the hidden row even if the current version also
            # matched further down, where a later cut to top_k could drop it.
            current = matched.get(str(current.get("id")), current)
            score = max(row.get("score") or 0, current.get("score") or 0)
            emit({**current, "score": score, "matched_version_id": row.get("id")}, ACTIVE, current)
    return result
