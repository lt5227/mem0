"""An extraction reply that cannot be parsed must never look like "nothing to remember".

The add pipeline used to log the parse error and return an empty result, so callers
saw a successful write that had stored nothing. A bad reply is now requested once
more, and a second bad reply raises the same ``LLMError`` as a failed model call.
"""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from mem0.exceptions import LLMError
from mem0.memory.main import AsyncMemory, Memory

FACT = "The API listens on port 8000"
GOOD = json.dumps({"memory": [{"id": "0", "text": FACT}]})
UNESCAPED_QUOTE = '{"memory": [{"id": "0", "text": "The "main" API listens on port 8000"}]}'
TRUNCATED = '{"memory": [{"id": "0", "text": "The API listens on port 8000"}, {"id": "1", "text": "The'
UNUSABLE = {
    "unescaped-quote": UNESCAPED_QUOTE,
    "truncated": TRUNCATED,
    "prose": "I could not find a tool for that.",
    "not-an-object": "[]",
    # The prompt asks for {"memory": []} when nothing is worth storing. Providers return
    # "" or None when the model produced no answer: blocked, truncated or reasoning only.
    "empty": "",
    "blank": " \n",
    "none": None,
    "only-thinking": "<think>Two facts here.</think>",
}

both_clients = pytest.mark.parametrize("memory_cls", [Memory, AsyncMemory])
every_unusable_reply = pytest.mark.parametrize("bad", UNUSABLE.values(), ids=UNUSABLE.keys())


def _memory(mocker, memory_cls, replies):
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
    memory.llm.generate_response.side_effect = replies
    memory.vector_store.search.return_value = []
    return memory


def _add(memory):
    arguments = ([{"role": "user", "content": FACT}], {"user_id": "u"}, {"user_id": "u"}, True)
    if isinstance(memory, AsyncMemory):
        memory._link_entities_for_memory = AsyncMock()
        return asyncio.run(memory._add_to_vector_store(*arguments))
    return memory._add_to_vector_store(*arguments)


@both_clients
@every_unusable_reply
def test_one_unusable_reply_is_requested_again(mocker, memory_cls, bad):
    memory = _memory(mocker, memory_cls, [bad, GOOD])

    assert [row["memory"] for row in _add(memory)] == [FACT]

    first, second = memory.llm.generate_response.call_args_list
    assert first == second
    memory.vector_store.insert.assert_called_once()
    memory.db.save_messages.assert_called_once()


@both_clients
@every_unusable_reply
def test_two_unusable_replies_raise_and_leave_nothing_behind(mocker, memory_cls, bad):
    # A third reply is available, so the test also proves that the retry is bounded.
    memory = _memory(mocker, memory_cls, [bad, bad, GOOD])

    with pytest.raises(LLMError, match="LLM extraction failed") as error:
        _add(memory)

    assert error.value.__cause__ is not None
    assert memory.llm.generate_response.call_count == 2
    memory.vector_store.insert.assert_not_called()
    # A caller that retries must not find this turn already in the message history.
    memory.db.save_messages.assert_not_called()


@both_clients
def test_a_failed_call_during_the_second_request_raises(mocker, memory_cls):
    outage = RuntimeError("503 from the provider")
    memory = _memory(mocker, memory_cls, [UNESCAPED_QUOTE, outage])

    with pytest.raises(LLMError, match="LLM extraction failed") as error:
        _add(memory)

    assert error.value.__cause__ is outage


@both_clients
@pytest.mark.parametrize("reply", ['{"memory": []}', '```json\n{"memory": []}\n```'], ids=["plain", "fenced"])
def test_a_valid_empty_result_is_neither_retried_nor_an_error(mocker, memory_cls, reply):
    memory = _memory(mocker, memory_cls, [reply, GOOD])

    assert _add(memory) == []

    assert memory.llm.generate_response.call_count == 1
    memory.vector_store.insert.assert_not_called()
    memory.db.save_messages.assert_called_once()
