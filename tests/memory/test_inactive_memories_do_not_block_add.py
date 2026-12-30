"""Expired, superseded and merged memories must not stop a fact from being stored again.

The add pipeline shows the extractor the ten closest stored memories and then drops
any extracted text whose hash matches one of them. Memories that reads already hide
used to take part in both steps, so a fact that became true again was silently lost.
"""

import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from mem0.memory.main import AsyncMemory, Memory

FACT = "The API listens on port 8000"


def _row(memory_id, text, **payload):
    payload = {"data": text, "hash": hashlib.md5(text.encode()).hexdigest(), **payload}
    return SimpleNamespace(id=memory_id, score=0.9, payload=payload)


def _memory(mocker, memory_cls, stored):
    mocker.patch("mem0.utils.factory.EmbedderFactory.create")
    mocker.patch("mem0.utils.factory.VectorStoreFactory.create")
    mocker.patch("mem0.utils.factory.LlmFactory.create")
    mocker.patch("mem0.memory.main.SQLiteManager")
    mocker.patch("mem0.memory.main.MEM0_TELEMETRY", False)
    mocker.patch("mem0.memory.main.capture_event")
    memory = memory_cls()
    memory.custom_instructions = None
    memory.db.get_last_messages.return_value = []
    memory.embedding_model.embed.return_value = [0.1, 0.2]
    memory.embedding_model.embed_batch.side_effect = lambda texts, _action: [[0.1, 0.2] for _ in texts]
    memory.llm.generate_response.return_value = json.dumps({"memory": [{"text": FACT}]})
    memory.vector_store.search.side_effect = lambda **kwargs: stored[: kwargs["top_k"]]
    return memory


def _add(memory):
    arguments = ([{"role": "user", "content": FACT}], {"user_id": "u"}, {"user_id": "u"}, True)
    if isinstance(memory, AsyncMemory):
        memory._link_entities_for_memory = AsyncMock()
        return asyncio.run(memory._add_to_vector_store(*arguments))
    return memory._add_to_vector_store(*arguments)


def _extraction_context(memory):
    return memory.llm.generate_response.call_args.kwargs["messages"][1]["content"]


@pytest.mark.parametrize("memory_cls", [Memory, AsyncMemory])
@pytest.mark.parametrize(
    "inactive",
    [
        {"expiration_date": "2020-01-01"},
        {"lifecycle_state": "superseded", "replaced_by": "newer"},
        {"lifecycle_state": "merged", "replaced_by": "fuller"},
    ],
    ids=["expired", "superseded", "merged"],
)
def test_a_fact_that_is_true_again_is_stored_again(mocker, memory_cls, inactive):
    memory = _memory(mocker, memory_cls, [_row("old", FACT, **inactive)])
    assert [row["memory"] for row in _add(memory)] == [FACT]


@pytest.mark.parametrize("memory_cls", [Memory, AsyncMemory])
def test_an_active_copy_still_prevents_an_exact_duplicate(mocker, memory_cls):
    memory = _memory(mocker, memory_cls, [_row("active", FACT, lifecycle_state="active")])
    assert _add(memory) == []


@pytest.mark.parametrize("memory_cls", [Memory, AsyncMemory])
def test_inactive_rows_do_not_use_up_the_extraction_context(mocker, memory_cls):
    stale = [_row(f"old-{i}", f"stale copy {i}", lifecycle_state="superseded") for i in range(12)]
    memory = _memory(mocker, memory_cls, [*stale, *(_row(f"live-{i}", f"live fact {i}") for i in range(12))])
    _add(memory)
    context = _extraction_context(memory)
    assert "stale copy" not in context
    assert sum(f'live fact {i}"' in context for i in range(12)) == 10
