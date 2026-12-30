"""Dream end to end against an in-memory vector store and a scripted model."""

import itertools
import json
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import db  # noqa: E402
import memory_store  # noqa: E402
from auth import require_admin, verify_auth  # noqa: E402
from dream import decisions, judge, runner, synthesis  # noqa: E402
from dream.config import load_config, save_config  # noqa: E402
from models import DreamCheck, DreamDecision, DreamRun  # noqa: E402
from routers import dream as dream_api  # noqa: E402
from routers import shared_memory  # noqa: E402

NOW = datetime.now(timezone.utc)


class FakeStore:
    """Every stored memory is similar to every other, so the rules decide, not the vectors."""

    def __init__(self):
        self.rows = {}

    def list(self, filters=None, top_k=None):
        wanted = (filters or {}).items()
        return [[item for item in self.rows.values() if all(item.payload.get(k) == v for k, v in wanted)][:top_k]]

    def get(self, vector_id):
        return self.rows.get(vector_id)

    def update(self, vector_id, vector=None, payload=None):
        self.rows[vector_id].payload = payload

    def search(self, query, vectors, top_k, filters=None):
        return [SimpleNamespace(id=item.id, payload=item.payload, score=0.9) for item in self.list(filters)[0]][:top_k]


class FakeMemory:
    def __init__(self):
        self.vector_store = FakeStore()
        self.embedding_model = SimpleNamespace(embed=lambda text, action: [1.0])

    def add(self, messages, infer, metadata, **entity):
        memory_id = str(uuid.uuid4())
        put(self, memory_id, messages[0]["content"], **entity, **metadata)
        return {"results": [{"id": memory_id}]}

    def delete(self, memory_id):
        del self.vector_store.rows[memory_id]


def put(memory, memory_id, text, *, age=0, user_id="u", agent_id="project:a", **payload):
    created = (NOW - timedelta(days=age)).isoformat()
    memory.vector_store.rows[memory_id] = SimpleNamespace(
        id=memory_id,
        payload={
            "data": text,
            "hash": f"hash:{text}",
            "user_id": user_id,
            "agent_id": agent_id,
            "created_at": created,
            **payload,
        },
    )


class FakeLlm:
    """Answers the first question of a judgment from ``relations`` and agrees on the second look."""

    def __init__(self):
        self.relations, self.volatile, self.replies, self.asked = {}, False, {}, []

    def generate_response(self, messages, response_format):
        system, question = messages[0]["content"], json.loads(messages[1]["content"])
        self.asked.append((system, question))
        if system in self.replies:
            reply = self.replies[system]
            return reply if isinstance(reply, str) else json.dumps(reply)
        if system == judge.JUDGE_PROMPT:
            found = [
                {
                    "id": item["id"],
                    "confidence": 0.95,
                    "reason": f"{item['text']} -> {question['new']['text']}",
                    **self.relations[item["text"]],
                }
                for item in question["older"]
                if item["text"] in self.relations
            ]
            return json.dumps({"relations": found, "volatile": self.volatile, "volatile_reason": "a count"})
        return json.dumps(
            {
                "verdict": "hide",
                "same_subject": True,
                "both_true": False,
                "lost": "",
                "confirmed": True,
                "old_statement": "a",
                "new_statement": "b",
                "confidence": 0.9,
            }
            if system != judge.VERIFY_EXPIRY_PROMPT
            else {"verdict": "expire", "lasting": "", "confidence": 0.9}
        )


@pytest.fixture
def world(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/app.db")
    db.Base.metadata.create_all(engine)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine, autoflush=False, expire_on_commit=False))
    memory, llm = FakeMemory(), FakeLlm()
    for module in (memory_store, decisions, runner, synthesis, shared_memory):
        monkeypatch.setattr(module, "get_memory_instance", lambda: memory)
    monkeypatch.setattr(runner, "dream_llm", lambda config: llm)
    save_config({"mode": "auto", "since": (NOW - timedelta(days=365)).isoformat()})
    return SimpleNamespace(memory=memory, llm=llm, payload=lambda key: memory.vector_store.rows[key].payload)


def judged(memory_id="new", **options):
    return runner.process(memory_id, load_config(), **options)


def all_decisions():
    with db.SessionLocal() as session:
        return session.scalars(select(DreamDecision).order_by(DreamDecision.created_at)).all()


SUPERSEDED, PARTIAL = {"relation": "superseded"}, {"relation": "partial"}


# --- Judging ---------------------------------------------------------------------


def test_every_stale_copy_is_superseded_and_nothing_is_deleted(world):
    put(world.memory, "old1", "port 8000", age=9)
    put(world.memory, "old2", "listens on 8000", age=5)
    put(world.memory, "other", "uses Redis", age=5)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED, "listens on 8000": SUPERSEDED}
    assert judged()["applied"] == 2
    for key in ("old1", "old2"):
        assert world.payload(key)["lifecycle_state"] == "superseded" and world.payload(key)["replaced_by"] == "new"
    assert "lifecycle_state" not in world.payload("other") and len(world.memory.vector_store.rows) == 4


def test_a_memory_that_still_holds_other_facts_is_corrected_not_hidden(world):
    put(world.memory, "old", "port 8000, logs in /var/log", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000, logs in /var/log": SUPERSEDED}
    world.llm.replies[judge.VERIFY_PROMPT] = {"verdict": "keep", "same_subject": True, "lost": "the log path"}
    assert judged()["correct"] == 1
    assert "lifecycle_state" not in world.payload("old")
    assert [item["by"] for item in world.payload("old")["corrections"]] == ["new"]


def test_a_duplicate_that_the_second_look_rejects_is_dropped(world):
    put(world.memory, "old", "120 tests pass", age=9)
    put(world.memory, "new", "125 tests pass")
    world.llm.relations = {"120 tests pass": {"relation": "duplicate"}}
    world.llm.replies[judge.VERIFY_PROMPT] = {"verdict": "keep", "same_subject": True, "lost": "the count"}
    assert not all_decisions() and judged()["judged"] == 1 and not all_decisions()


def test_two_statements_that_can_both_hold_change_nothing(world):
    put(world.memory, "old", "the maximum heap is 8 GB", age=9)
    put(world.memory, "new", "a maximum heap of 6 GB is recommended")
    world.llm.relations = {"the maximum heap is 8 GB": SUPERSEDED}
    world.llm.replies[judge.VERIFY_PROMPT] = {"verdict": "hide", "same_subject": True, "both_true": True, "lost": ""}
    world.llm.replies[judge.VERIFY_NOTE_PROMPT] = {
        "old_statement": "a",
        "new_statement": "b",
        "both_true": True,
        "confirmed": True,
        "confidence": 1,
    }
    assert judged()["judged"] == 1 and not all_decisions()


def test_a_barer_restatement_is_merged_into_the_older_fuller_memory_and_confirms_it(world):
    put(world.memory, "old", "port 9000 because 8000 is taken", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 9000 because 8000 is taken": {"relation": "duplicate", "keep": "old"}}
    judged()
    assert world.payload("new")["lifecycle_state"] == "merged" and world.payload("new")["replaced_by"] == "old"
    assert world.payload("old")["last_confirmed_at"] == world.payload("new")["created_at"]
    decisions.undo(all_decisions()[0].id)
    assert "last_confirmed_at" not in world.payload("old") and "lifecycle_state" not in world.payload("new")


def test_a_passing_state_expires_but_lasting_facts_stop_it(world):
    put(world.memory, "new", "8,032 cases checked")
    world.llm.volatile = True
    judged()
    expires = (NOW + timedelta(days=14)).date().isoformat()
    assert world.payload("new")["expiration_date"] == expires and world.payload("new")["expiration_source"] == "dream"

    put(world.memory, "conclusion", "the sort never ran the fallback")
    world.llm.replies[judge.VERIFY_EXPIRY_PROMPT] = {"verdict": "expire", "lasting": "the conclusion", "confidence": 1}
    judged("conclusion")
    assert "expiration_date" not in world.payload("conclusion")


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "sorry",
        "[]",
        '{"relations": "all"}',
        '{"relations": [{"id": "99", "relation": "superseded"}, 7]}',
        '{"relations": [{"id": "1", "relation": "delete"}]}',
    ],
)
def test_a_malformed_answer_changes_nothing(world, answer):
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    before = dict(world.payload("old"))
    world.llm.replies[judge.JUDGE_PROMPT] = answer
    judged()
    assert world.payload("old") == before and not all_decisions()


@pytest.mark.parametrize(
    "older",
    [
        {"user_id": "someone-else"},
        {"agent_id": "project:b"},
        {"age": -1},
        {"type": "native_memory"},
        {"type": "session_summary"},
        {"pinned": True},
        {"synthesized": True},
        {"expiration_date": "2020-01-01"},
        {"capture_packet_id": "p1"},
    ],
)
def test_some_memories_are_never_shown_to_the_model_as_older_versions(world, older):
    put(world.memory, "old", "port 8000", **{"age": 9, **older})
    put(world.memory, "current", "keeps candidates non-empty", age=9)
    put(world.memory, "new", "port 9000", capture_packet_id="p1")
    judged()
    assert [item["text"] for item in world.llm.asked[0][1]["older"]] == ["keeps candidates non-empty"]


def test_an_already_replaced_memory_is_not_compared_again(world):
    put(world.memory, "v1", "port 7000", age=20, lifecycle_state="superseded", replaced_by="v2")
    put(world.memory, "v2", "port 8000", age=10)
    put(world.memory, "new", "port 9000")
    judged()
    assert [item["text"] for item in world.llm.asked[0][1]["older"]] == ["port 8000"]


def test_supersedes_named_by_the_client_is_applied_without_asking(world):
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "foreign", "port 8000", age=9, user_id="someone-else")
    put(world.memory, "new", "port 9000", supersedes=["old", "foreign", "missing"])
    judged(auto=False)
    assert world.payload("old")["replaced_by"] == "new" and "replaced_by" not in world.payload("foreign")
    assert [item.decided_by for item in all_decisions() if item.status == "applied"] == ["client"]


# --- Deciding ----------------------------------------------------------------------


def test_review_mode_waits_for_approval_and_undo_restores_the_payload(world):
    save_config({"mode": "review"})
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED}
    before = dict(world.payload("old"))
    assert judged()["review"] == 1 and world.payload("old") == before
    [decision] = all_decisions()
    decisions.apply(decision.id)
    assert world.payload("old")["replaced_by"] == "new"
    decisions.undo(decision.id)
    assert world.payload("old") == before


@pytest.mark.parametrize("settle", ["reject", "undo"])
def test_what_a_person_turned_down_is_not_proposed_again_until_the_text_changes(world, settle):
    save_config({"mode": "review"})
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED, "port 8001": SUPERSEDED}
    judged()
    [decision] = all_decisions()
    if settle == "undo":
        decisions.apply(decision.id)
    getattr(decisions, settle)(decision.id)
    judged()
    assert len(all_decisions()) == 1
    world.payload("old").update(data="port 8001", hash="hash:port 8001")
    judged()
    assert len(all_decisions()) == 2


def test_low_confidence_waits_for_review_even_in_auto_mode(world):
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED}
    world.llm.replies[judge.VERIFY_PROMPT] = {
        "verdict": "hide",
        "same_subject": True,
        "both_true": False,
        "lost": "",
        "confidence": 0.5,
    }
    judged()
    assert [item.status for item in all_decisions()] == ["pending"] and "replaced_by" not in world.payload("old")


@pytest.mark.parametrize(
    "new, status", [({}, "pending"), ({"attributed_to": "user"}, "applied"), ({"type": "decision"}, "applied")]
)
def test_a_recorded_decision_is_not_retired_by_a_machine_made_note(world, new, status):
    put(world.memory, "old", "port 8000", age=9, type="decision")
    put(world.memory, "new", "port 9000", **new)
    world.llm.relations = {"port 8000": SUPERSEDED}
    judged()
    assert [item.status for item in all_decisions()] == [status]


@pytest.mark.parametrize(
    "change",
    [
        lambda w: w.payload("old").update(hash="edited"),
        lambda w: w.payload("new").update(hash="edited"),
        lambda w: w.payload("old").update(pinned=True),
        lambda w: w.payload("old").update(lifecycle_state="merged", replaced_by="new"),
        lambda w: w.payload("new").update(lifecycle_state="superseded", replaced_by="old"),
        lambda w: w.payload("new").update(expiration_date="2020-01-01"),
        lambda w: w.memory.delete("new"),
        lambda w: w.memory.delete("old"),
    ],
)
def test_approving_a_decision_that_no_longer_fits_changes_nothing(world, change):
    save_config({"mode": "review"})
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED}
    judged()
    change(world)
    before = {key: dict(item.payload) for key, item in world.memory.vector_store.rows.items()}
    with pytest.raises(decisions.Conflict):
        decisions.apply(all_decisions()[0].id)
    assert {key: item.payload for key, item in world.memory.vector_store.rows.items()} == before
    assert all_decisions()[0].status == "stale"


# --- Deleting and editing --------------------------------------------------------------


def chain(world):
    put(world.memory, "v1", "port 7000", age=20)
    put(world.memory, "v2", "port 8000", age=10)
    put(world.memory, "v3", "port 9000")
    world.llm.relations = {"port 7000": SUPERSEDED}
    judged("v2")
    world.llm.relations = {"port 8000": SUPERSEDED}
    judged("v3")


def test_deleting_a_middle_version_links_the_oldest_to_the_current_one(world):
    chain(world)
    outcome = memory_store.delete_memory_and_links("v2")
    decisions.forget(outcome["deleted"])
    assert outcome == {"deleted": ["v2"], "restored": []} and world.payload("v1")["replaced_by"] == "v3"
    decision = next(item for item in all_decisions() if item.memory_id == "v1")
    assert decision.target_id == "v3" and decision.reason == ""
    decisions.undo(decision.id)
    assert "replaced_by" not in world.payload("v1")


def test_deleting_the_current_version_restores_or_removes_the_older_ones(world):
    chain(world)
    assert memory_store.delete_memory_and_links("v3")["restored"] == ["v2"]
    assert world.payload("v1")["replaced_by"] == "v2" and "replaced_by" not in world.payload("v2")
    assert sorted(memory_store.delete_memory_and_links("v2", delete_linked=True)["deleted"]) == ["v1", "v2"]
    assert not world.memory.vector_store.rows


def test_linked_versions_that_the_caller_may_not_delete_are_restored(world):
    chain(world)
    outcome = memory_store.delete_memory_and_links("v3", delete_linked=True, may_delete=lambda row: row["id"] != "v1")
    assert sorted(outcome["deleted"]) == ["v2", "v3"] and outcome["restored"] == ["v1"]


def test_deleting_a_memory_removes_every_note_that_quotes_it(world):
    put(world.memory, "old", "port 8000, logs in /var/log", age=9)
    put(world.memory, "new", "password is hunter2")
    world.llm.relations = {"port 8000, logs in /var/log": PARTIAL}
    judged()
    assert "hunter2" in json.dumps(world.payload("old"))
    decisions.forget(memory_store.delete_memory_and_links("new")["deleted"])
    assert "hunter2" not in json.dumps(world.payload("old"))
    assert [(item.status, item.reason) for item in all_decisions()] == [("stale", "")]


def test_editing_the_text_makes_a_memory_current_again(world, monkeypatch):
    queued = []
    monkeypatch.setattr(runner, "judge_later", queued.extend)
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED}
    judged()
    runner.after_update("old", world.payload("old")["hash"])
    assert "replaced_by" in world.payload("old") and not queued  # A metadata change keeps the mark.
    world.payload("old").update(data="port 9001", hash="hash:port 9001")
    runner.after_update("old", "hash:port 8000")
    assert "replaced_by" not in world.payload("old") and queued == ["old"]
    assert all_decisions()[0].status == "stale"
    assert judge.effective_date(memory_store.get_memory_row("old")) > judge.effective_date(
        memory_store.get_memory_row("new")
    )


# --- Runs --------------------------------------------------------------------------------


def finished(run_id):
    for thread in threading.enumerate():
        if (
            thread.name.startswith("dream-")
            and thread is not threading.current_thread()
            and not thread.name.startswith("dream_")
        ):
            thread.join(10)
    with db.SessionLocal() as session:
        return session.get(DreamRun, run_id)


def test_backfill_judges_history_once_and_can_be_repeated(world):
    save_config({"since": NOW.isoformat()})
    chain_texts = {"v1": 30, "v2": 20, "v3": 10}
    for key, age in chain_texts.items():
        put(world.memory, key, key, age=age)
    assert runner.sweep() == {} and not world.llm.asked  # History is not touched unasked.
    run = finished(runner.start_backfill(auto=False))
    assert (run.status, run.stats["done"], run.stats["judged"]) == ("succeeded", 3, 3)
    asked = len(world.llm.asked)
    assert finished(runner.start_backfill()).stats["total"] == 0 and len(world.llm.asked) == asked


def test_one_memory_that_cannot_be_saved_does_not_end_the_run(world, monkeypatch):
    for number in range(4):
        put(world.memory, f"m{number}", f"m{number}", age=1)
    save = runner._mark_checked

    def flaky(memory_id, *args):
        if memory_id == "m1":
            raise ConnectionError("database restarted")
        save(memory_id, *args)

    monkeypatch.setattr(runner, "_mark_checked", flaky)
    run = finished(runner.start_backfill())
    assert (run.status, run.stats["judged"], run.stats["failed"]) == ("succeeded", 3, 1)


def test_only_one_run_is_active_at_a_time(world):
    with runner._exclusive():
        with pytest.raises(runner.Busy):
            runner.start_backfill()
    assert finished(runner.start_backfill()).status == "succeeded"


def test_a_run_that_died_with_its_process_is_closed(world):
    dead = runner._open_run("backfill", {})
    runner.sweep()
    assert finished(dead).status == "interrupted"


@pytest.mark.parametrize("concurrency", [1, 4])
def test_a_failing_model_stops_the_run_at_once(world, monkeypatch, concurrency):
    monkeypatch.setattr(runner, "MAX_FAILURES_IN_A_ROW", 3)
    for number in range(20):
        put(world.memory, f"m{number}", f"m{number}", age=1)
    world.llm.replies[judge.JUDGE_PROMPT] = "no"
    save_config({"concurrency": concurrency})
    run = finished(runner.start_backfill())
    assert run.status == "failed" and "3 failures in a row" in run.error
    # Only calls that were already under way may still finish.
    assert 3 <= run.stats["failed"] == run.stats["done"] <= 3 + concurrency - 1
    with db.SessionLocal() as session:
        assert len(session.scalars(select(DreamCheck)).all()) == run.stats["done"]


def test_a_cancelled_run_leaves_the_rest_unjudged(world, monkeypatch):
    ticks = itertools.count(step=10)  # Every look at the clock finds that it is time to save the progress.
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    for number in range(100):
        put(world.memory, f"m{number}", f"m{number}", age=1)

    def process(memory_id, config, *, auto, run_id):
        with db.SessionLocal() as session:
            session.get(DreamRun, run_id).status = "cancelling"
            session.commit()
        time.sleep(0.05)
        return Counter(judged=1)

    monkeypatch.setattr(runner, "process", process)
    save_config({"concurrency": 1})
    run = finished(runner.start_backfill())
    assert run.status == "cancelled" and run.error is None
    assert 1 <= run.stats["judged"] == run.stats["done"] < 100


def test_the_sweep_retries_a_failed_memory_a_few_times(world, monkeypatch):
    monkeypatch.setattr(runner, "MAX_FAILURES_IN_A_ROW", 3)
    for number in range(8):
        put(world.memory, f"m{number}", f"m{number}", age=1)
    world.llm.replies[judge.JUDGE_PROMPT] = "no"
    save_config({"concurrency": 1})
    finished(runner.start_backfill())
    with db.SessionLocal() as session:
        for check in session.scalars(select(DreamCheck)):
            check.attempts = runner.MAX_ATTEMPTS
        session.commit()
    waiting = runner.unchecked(
        [memory_store.serialize_memory(item) for item in world.memory.vector_store.rows.values()]
    )
    assert len(waiting) == 5


def test_the_sweep_judges_new_memories_that_were_missed(world):
    put(world.memory, "missed", "port 9000", age=1)
    put(world.memory, "fresh", "just stored")  # Still in the queue of the request that stored it.
    assert runner.sweep()["judged"] == 1
    with db.SessionLocal() as session:
        assert session.scalars(select(DreamCheck.memory_id)).all() == ["missed"]


def test_the_sweep_clears_marks_whose_replacement_was_deleted_elsewhere(world):
    chain(world)
    world.memory.delete("v3")  # For example through delete_all, which knows no links.
    assert runner.sweep()["restored"] == 1
    assert "replaced_by" not in world.payload("v2") and world.payload("v1")["replaced_by"] == "v2"
    assert all(not item.reason for item in all_decisions() if "v3" in (item.memory_id, item.target_id))


def test_off_mode_never_calls_the_model(world):
    save_config({"mode": "off"})
    put(world.memory, "new", "port 9000", age=1)
    runner._judge_new("new")
    assert runner.sweep() == {} and not world.llm.asked


# --- Synthesis ------------------------------------------------------------------------------


def test_a_pattern_links_its_evidence_and_expires_with_it(world):
    save_config({"synthesis": {"enabled": True, "min_memories": 5, "since": (NOW - timedelta(days=60)).isoformat()}})
    for number in range(6):
        put(world.memory, f"m{number}", f"m{number}", age=number + 1)
    world.llm.replies[synthesis.SYNTHESIS_PROMPT] = {
        "patterns": [
            {"text": "Always checks twice", "evidence": ["1", "2", "3"]},
            {"text": "Too little evidence", "evidence": ["4", "5"]},
            {"text": "Invented evidence", "evidence": ["1", "77", "88"]},
        ]
    }
    assert runner.sweep()["synthesized"] == 1
    [pattern] = [item for item in world.memory.vector_store.rows.values() if item.payload.get("synthesized")]
    assert pattern.payload["data"] == "Always checks twice" and pattern.payload["type"] == "pattern"
    sources = pattern.payload["source_memory_ids"]
    assert len(sources) == 3 and all("lifecycle_state" not in world.payload(key) for key in sources)
    assert "synthesized" not in runner.sweep()  # Not due again for a week.
    for key in sources[:2]:
        world.memory.delete(key)
    assert runner.sweep()["patterns_expired"] == 1 and pattern.payload["expiration_source"] == "dream"


def test_undoing_a_synthesis_removes_only_the_pattern(world):
    save_config({"synthesis": {"enabled": True, "min_memories": 5}})
    for number in range(6):
        put(world.memory, f"m{number}", f"m{number}", age=number + 1)
    world.llm.replies[synthesis.SYNTHESIS_PROMPT] = {"patterns": [{"text": "P", "evidence": ["1", "2", "3"]}]}
    assert "synthesized" not in runner.sweep()  # The schedule starts with memories stored from now on.
    assert finished(runner.start_synthesis(user_id="u", bucket="project:a")).stats["patterns"] == 1
    decisions.undo(next(item for item in all_decisions() if item.action == "synthesize").id)
    assert sorted(world.memory.vector_store.rows) == [f"m{number}" for number in range(6)]


# --- HTTP ----------------------------------------------------------------------------------------


@pytest.fixture
def http(world):
    app = FastAPI()
    app.include_router(dream_api.router)
    app.include_router(shared_memory.router)
    app.dependency_overrides[verify_auth] = lambda: None
    app.dependency_overrides[require_admin] = lambda: None
    app.dependency_overrides[db.get_db] = db.get_db
    dependency = dream_api.get_db

    def session():
        with db.SessionLocal() as current:
            yield current

    app.dependency_overrides[dependency] = session
    with TestClient(app) as client:
        yield client


def test_the_review_queue_shows_both_texts_and_applies_in_bulk(world, http):
    save_config({"mode": "review"})
    put(world.memory, "old1", "port 8000", age=9)
    put(world.memory, "old2", "listens on 8000", age=8)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED, "listens on 8000": SUPERSEDED}
    judged()
    queue = http.get("/v1/dream/decisions", params={"status": "pending"}).json()
    assert http.get("/v1/dream/decisions", params={"settled": True}).json()["total"] == 0
    assert queue["total"] == 2 and {item["memory"]["memory"] for item in queue["items"]} == {
        "port 8000",
        "listens on 8000",
    }
    assert {item["target"]["memory"] for item in queue["items"]} == {"port 9000"}
    assert http.post("/v1/dream/decisions/bulk", json={"operation": "apply"}).status_code == 400
    done = http.post("/v1/dream/decisions/bulk", json={"operation": "apply", "action": "supersede"}).json()
    assert done == {"done": 2, "conflicts": 0, "remaining": 0}
    stats = http.get("/v1/dream/stats").json()
    assert (stats["total"], stats["active"], stats["superseded"], stats["pending"]) == (3, 1, 2, 0)
    story = http.get("/v1/dream/memories/new").json()
    assert [item["id"] for item in story["older_versions"]] == ["old1", "old2"]
    assert http.get("/v1/dream/memories/old1").json()["current_version"]["id"] == "new"
    first = queue["items"][0]["id"]
    assert http.post(f"/v1/dream/decisions/{first}/undo").json()["status"] == "undone"
    assert http.post(f"/v1/dream/decisions/{first}/undo").status_code == 400
    assert http.post(f"/v1/dream/decisions/{uuid.uuid4()}/apply").status_code == 404


def test_config_rejects_unknown_and_out_of_range_values(world, http):
    assert http.patch("/v1/dream/config", json={"min_confidence": 2}).status_code == 400
    assert http.patch("/v1/dream/config", json={"typo": True}).status_code == 400
    changed = http.patch("/v1/dream/config", json={"mode": "review", "synthesis": {"enabled": True}}).json()
    assert changed["mode"] == "review" and changed["synthesis"]["since"] and changed["synthesis"]["interval_days"] == 7


def test_the_environment_decides_the_mode_until_someone_sets_one(world, monkeypatch):
    with db.SessionLocal() as session:
        session.query(dream_api.DreamCheck).delete()
        session.execute(db.Base.metadata.tables["settings"].delete())
        session.commit()
    save_config({})
    monkeypatch.setenv("MEM0_DREAM_MODE", "off")
    assert load_config().mode == "off"
    save_config({"mode": "auto"})
    assert load_config().mode == "auto"


def test_a_preview_records_and_changes_nothing(world, http):
    put(world.memory, "old", "port 8000", age=9)
    put(world.memory, "new", "port 9000")
    world.llm.relations = {"port 8000": SUPERSEDED}
    [proposal] = http.post("/v1/dream/memories/new/preview").json()["proposals"]
    assert proposal["action"] == "supersede" and proposal["memory"]["id"] == "old"
    assert not all_decisions() and "replaced_by" not in world.payload("old")


def test_a_shared_delete_restores_the_older_version_and_reports_it(world, http):
    chain(world)
    scope = {"user_id": "u", "source_client": "codex", "project_id": "a", "scope": "project"}
    world.memory.get = lambda memory_id: memory_store.get_memory_row(memory_id)
    body = http.delete("/v1/shared-memory/memories/v3", params=scope).json()
    assert body["restored"] == ["v2"]
    assert all(item.reason == "" for item in all_decisions() if item.target_id == "v3")


# --- The unscoped /search route -------------------------------------------------------------


def searchable(world):
    calls = []

    def search(query, filters, top_k=20, **params):
        calls.append({"filters": filters, "top_k": top_k, **params})
        hits = world.memory.vector_store.search(query, None, top_k, filters)
        return {"results": [{**memory_store.serialize_memory(hit), "score": hit.score} for hit in hits]}

    world.memory.search = search
    return calls


def test_the_unscoped_search_returns_current_versions_and_fills_the_page(world):
    calls = searchable(world)
    put(world.memory, "new", "port 9000")
    for number in range(3):
        put(world.memory, f"old{number}", "port 8000", lifecycle_state="superseded", replaced_by="new")
    put(world.memory, "other", "uses Redis")
    found = memory_store.search_current("port", {"user_id": "u"}, top_k=3)["results"]
    assert [item["id"] for item in found] == ["new", "other"] and [call["top_k"] for call in calls] == [3, 12]
    everything = memory_store.search_current("port", {"user_id": "u"}, latest_only=False, top_k=5)["results"]
    assert len(everything) == 5 and everything[1]["memory"] == "[Outdated; current version id=new] port 8000"


def test_a_current_version_that_misses_the_callers_filters_is_not_swapped_in(world):
    searchable(world)
    put(world.memory, "old", "port 8000", topic="net", lifecycle_state="superseded", replaced_by="new")
    put(world.memory, "new", "port 9000")
    assert memory_store.search_current("port", {"user_id": "u", "topic": "net"})["results"] == []


def test_a_search_without_lifecycle_marks_passes_through_unchanged(world):
    calls = searchable(world)
    put(world.memory, "a", "port 9000")
    [found] = memory_store.search_current("port", {"user_id": "u"}, threshold=0.3)["results"]
    assert found["memory"] == "port 9000" and calls == [{"filters": {"user_id": "u"}, "top_k": 20, "threshold": 0.3}]
