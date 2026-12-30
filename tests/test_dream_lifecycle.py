"""Read rules for memories that a newer memory replaced, merged or corrected."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from memory_lifecycle import (  # noqa: E402
    Resolver,
    apply_read_rules,
    label,
    reader_notes,
)


def row(memory_id, *, user="u", bucket="project:a", created="2026-01-01T00:00:00+00:00", score=None, **metadata):
    result = {
        "id": memory_id,
        "memory": f"text {memory_id}",
        "user_id": user,
        "agent_id": bucket,
        "created_at": created,
        "metadata": metadata,
    }
    return {**result, "score": score} if score is not None else result


def replaced(memory_id, by, state="superseded", **kwargs):
    return row(memory_id, lifecycle_state=state, replaced_by=by, **kwargs)


def resolver(*rows, explicit=None):
    return Resolver({item["id"]: item for item in rows}.get, explicit or {})


def read(rows, stored, **options):
    options = {"latest_only": True, "include_merged": False, **options}
    return [item["id"] for item in apply_read_rules(rows, resolver(*stored), **options)]


def test_a_chain_resolves_to_its_newest_member():
    a, b, c = replaced("a", "b"), replaced("b", "c"), row("c")
    state, current = resolver(a, b, c).resolve(a)
    assert (state, current["id"]) == ("superseded", "c")


@pytest.mark.parametrize(
    "replacement",
    [
        None,
        row("b", user="someone-else"),
        row("b", bucket="private:a:codex"),
        row("b", expiration_date="2020-01-01"),
    ],
)
def test_a_mark_without_a_standing_replacement_hides_nothing(replacement):
    a = replaced("a", "b")
    assert resolver(*filter(None, [a, replacement])).resolve(a) == ("active", a)


def test_a_snapshot_that_dream_expired_keeps_the_staler_one_hidden():
    a, b = replaced("a", "b"), row("b", expiration_date="2020-01-01", expiration_source="dream")
    assert resolver(a, b).resolve(a)[0] == "superseded"


def test_a_loop_hides_nothing():
    a, b = replaced("a", "b"), replaced("b", "a")
    assert resolver(a, b).resolve(a) == ("active", a)


def test_supersedes_written_by_a_client_counts_without_a_mark():
    a, b = row("a"), row("b")
    assert resolver(a, b, explicit={"a": "b"}).resolve(a) == ("superseded", b)


def test_search_puts_the_current_version_at_the_rank_of_the_hidden_one():
    old, new, other = replaced("old", "new", score=0.9), row("new"), row("other", score=0.5)
    found = apply_read_rules(
        [old, other], resolver(old, new, other), latest_only=True, include_merged=False, may_return=lambda item: True
    )
    assert [item["id"] for item in found] == ["new", "other"]
    assert found[0]["score"] == 0.9 and found[0]["matched_version_id"] == "old"


def test_the_current_version_is_returned_once_and_never_out_of_scope():
    old, new = replaced("old", "new", score=0.9), row("new", score=0.4)
    assert read([old, new], [old, new], may_return=lambda item: True) == ["new"]
    assert read([old], [old, new], may_return=lambda item: False) == []


def test_flags_show_superseded_and_merged_memories_separately():
    stored = [replaced("old", "new"), replaced("dup", "new", state="merged"), row("new")]
    assert read(stored, stored) == ["new"]
    assert read(stored, stored, latest_only=False) == ["old", "new"]
    assert read(stored, stored, latest_only=False, include_merged=True) == ["old", "dup", "new"]


def test_a_correction_is_shown_only_while_its_source_exists():
    old = row("old", corrections=[{"by": "new", "note": "The port is 9000 now"}, {"by": "gone", "note": "secret"}])
    new = row("new", created="2026-02-03T00:00:00+00:00")
    [shown] = apply_read_rules([old], resolver(old, new), latest_only=True, include_merged=False)
    assert shown["corrections"] == [{"id": "new", "note": "The port is 9000 now", "date": "2026-02-03"}]
    assert reader_notes(shown) == "[Correction 2026-02-03: The port is 9000 now] "


def test_only_the_three_newest_corrections_are_shown():
    sources = [row(f"n{day}", created=f"2026-01-0{day}T00:00:00+00:00") for day in range(1, 6)]
    old = row("old", corrections=[{"by": item["id"], "note": item["id"]} for item in reversed(sources)])
    assert [note["note"] for note in resolver(old, *sources).corrections(old)] == ["n3", "n4", "n5"]


def test_a_dangling_mark_is_not_exposed():
    old = replaced("old", "gone")
    shown = label(old, *resolver(old).resolve(old))
    assert shown["lifecycle_state"] == "active" and "replaced_by" not in shown
