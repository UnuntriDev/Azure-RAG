"""Tests for the SSE chat stream: what gets saved, when, and what the client is told."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool
from sqlalchemy import select

from app.db.models import Conversation, Message, Trace
from app.routers import chat as chat_module
from app.schemas.chat import ChatRequest

CHUNK = {
    "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "filename": "test.pdf",
    "page": 1,
    "location": "s. 1",
    "chunk_index": 0,
    "content": "tekst",
    "score": 1.0,
}


@pytest.fixture()
def sessions(session_factory):
    with (
        patch.object(chat_module, "SessionLocal", session_factory),
        patch.object(chat_module, "hybrid_search", AsyncMock(return_value=[CHUNK])),
        patch.object(chat_module, "standalone_question", AsyncMock(return_value="Czynsz w B?")),
        patch.object(chat_module.limiter, "enabled", False),
    ):
        yield session_factory


async def _start(db, tokens, conversation_id=None, agent=False):
    """Call the endpoint (classic RAG mode by default) and return its event iterator."""
    openai = MagicMock()
    openai.chat.completions.create = AsyncMock(return_value=tokens)
    response = await chat_module.chat(
        request=MagicMock(),
        req=ChatRequest(question="Pytanie?", agent=agent, conversation_id=conversation_id),
        db=db,
        search=MagicMock(),
        openai_client=openai,
        settings=MagicMock(),
        user_id=None,
    )
    return response.body_iterator


def _token(text, finish_reason=None):
    choice = SimpleNamespace(delta=SimpleNamespace(content=text), finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice])


async def _tokens(*texts, then=None):
    for text in texts:
        yield _token(text)
    if then:
        await then()


async def _answers(sessions):
    async with sessions() as db:
        rows = await db.scalars(select(Message).where(Message.role == "assistant"))
        return [(m.content, len(m.sources)) for m in rows]


def _parse(event):
    name, data = event.strip().split("\n")
    return name.removeprefix("event: "), json.loads(data.removeprefix("data: "))


async def test_answer_is_saved_before_done(sessions):
    async with sessions() as db:
        names = []
        async for event in await _start(db, _tokens("Ala ", "ma")):
            name, data = _parse(event)
            names.append(name)
            if name == "done":
                assert await _answers(sessions) == [("Ala ma", 1)]
                async with sessions() as check:  # the id the client will rate
                    saved = await check.get(Message, uuid.UUID(data["message_id"]))
                assert saved.content == "Ala ma"
    assert names == ["conversation", "delta", "delta", "sources", "done"]


async def test_no_connection_is_held_while_streaming(sessions):
    async with sessions() as db:
        async for event in await _start(db, _tokens("Ala")):
            if _parse(event)[0] == "delta":
                assert not db.in_transaction()


async def test_failed_save_is_reported_instead_of_done(sessions):
    broken = MagicMock(side_effect=RuntimeError("secret-host"))
    async with sessions() as db:
        with patch.object(chat_module, "SessionLocal", broken):
            events = [e async for e in await _start(db, _tokens("Ala"))]
    assert [_parse(e)[0] for e in events][-1] == "error"
    assert not any("event: done" in e or "secret-host" in e for e in events)


async def test_generation_error_does_not_leak_details(sessions):
    fail = AsyncMock(side_effect=RuntimeError("secret-host"))
    async with sessions() as db:
        events = [e async for e in await _start(db, _tokens("Ala", then=fail))]
    assert _parse(events[-1])[0] == "error"
    assert "secret-host" not in events[-1]


async def test_disconnect_while_waiting_for_a_token_keeps_the_partial_answer(sessions):
    async with sessions() as db:
        stream = await _start(db, _tokens("Ala", then=asyncio.Event().wait))

        async def consume():
            async for _ in stream:
                pass

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.gather(*chat_module._save_tasks)
    assert await _answers(sessions) == [("Ala", 1)]


async def test_disconnect_while_sending_keeps_the_partial_answer(sessions):
    async with sessions() as db:
        stream = await _start(db, _tokens("Ala", "ma"))
        async for event in stream:
            if _parse(event)[0] == "delta":
                break
        await stream.aclose()
        await asyncio.gather(*chat_module._save_tasks)
    assert await _answers(sessions) == [("Ala", 1)]


async def test_new_message_moves_the_conversation_up(sessions):
    old = datetime(2020, 1, 1, tzinfo=UTC)
    async with sessions() as db:
        conv = Conversation(title="Stara", updated_at=old)
        db.add(conv)
        await db.commit()
        conv_id = conv.id
    async with sessions() as db:
        stream = await _start(db, _tokens("Ala"), conversation_id=conv_id)
        async with sessions() as check:  # the question alone, before any answer
            assert (await check.get(Conversation, conv_id)).updated_at.year > 2020
        async for _ in stream:
            pass


async def test_model_failure_keeps_the_part_already_shown(sessions):
    fail = AsyncMock(side_effect=RuntimeError("quota"))
    async with sessions() as db:
        events = [e async for e in await _start(db, _tokens("Ala ", "ma", then=fail))]
        await asyncio.gather(*chat_module._save_tasks)
    assert _parse(events[-1])[0] == "error"
    assert await _answers(sessions) == [("Ala ma", 1)]


async def test_answer_cut_by_the_length_limit_says_so(sessions):
    async def tokens():
        yield _token("Ala")
        yield _token(None, finish_reason="length")

    async with sessions() as db:
        events = [_parse(e) async for e in await _start(db, tokens())]
    assert events[2] == ("delta", {"content": chat_module.CUT_OFF_NOTE})
    assert await _answers(sessions) == [("Ala" + chat_module.CUT_OFF_NOTE, 1)]


async def test_follow_up_question_is_rewritten_before_the_search(sessions):
    async with sessions() as db:
        conv = Conversation(title="Umowy")
        db.add(conv)
        await db.flush()
        db.add(
            Message(conversation_id=conv.id, role="user", content="Jaki jest czynsz w umowie A?")
        )
        db.add(Message(conversation_id=conv.id, role="assistant", content="2000 zł"))
        await db.commit()
        conv_id = conv.id
    async with sessions() as db:
        async for _ in await _start(db, _tokens("x"), conversation_id=conv_id):
            pass
    history, question = chat_module.standalone_question.await_args.args[2:]
    assert [m["content"] for m in history] == ["Jaki jest czynsz w umowie A?", "2000 zł"]
    assert question == "Pytanie?"
    assert chat_module.hybrid_search.await_args.args[3] == "Czynsz w B?"


async def test_first_question_is_searched_as_asked(sessions):
    async with sessions() as db:
        async for _ in await _start(db, _tokens("x")):
            pass
    chat_module.standalone_question.assert_not_awaited()
    assert chat_module.hybrid_search.await_args.args[3] == "Pytanie?"


async def test_deleting_a_conversation_removes_its_traces(sessions):
    async with sessions() as db:
        events = [_parse(e) async for e in await _start(db, _tokens("Ala"))]
    conversation_id = events[0][1]["id"]
    async with sessions() as db:
        await chat_module.delete_conversation(
            chat_module.uuid.UUID(conversation_id), db=db, user_id=None
        )
        assert list(await db.scalars(select(Trace))) == []


async def _conversation(sessions, *messages):
    """Save (role, content) messages one second apart and return the conversation id."""
    start = datetime(2020, 1, 1, tzinfo=UTC)
    async with sessions() as db:
        conv = Conversation(title="t")
        db.add(conv)
        await db.flush()
        for i, (role, content) in enumerate(messages):
            created_at = start + timedelta(seconds=i)
            db.add(
                Message(conversation_id=conv.id, role=role, content=content, created_at=created_at)
            )
        await db.commit()
        return conv.id


async def _ask(sessions, conversation_id):
    """Ask "Pytanie?" and return the history the model got with it."""
    with patch.object(chat_module, "build_messages", wraps=chat_module.build_messages) as build:
        async with sessions() as db:
            async for _ in await _start(db, _tokens("x"), conversation_id=conversation_id):
                pass
    return [m["content"] for m in build.call_args.kwargs["history"] or []]


async def test_model_gets_only_the_newest_messages_in_order(sessions):
    texts = [f"m{i}" for i in range(30)]
    roles = ["user", "assistant"] * 15
    conv_id = await _conversation(sessions, *zip(roles, texts, strict=True))
    assert await _ask(sessions, conv_id) == texts[-20:]


@pytest.mark.parametrize(
    ("answer", "times_saved", "history"),
    [
        ([], 1, []),
        ([("assistant", "Część")], 2, ["Pytanie?", "Część"]),
    ],
)
async def test_retry_saves_the_question_again_only_after_an_answer(
    sessions, answer, times_saved, history
):
    conv_id = await _conversation(sessions, ("user", "Pytanie?"), *answer)
    assert await _ask(sessions, conv_id) == history
    async with sessions() as db:
        questions = list(await db.scalars(select(Message.content).where(Message.role == "user")))
    assert questions == ["Pytanie?"] * times_saved


class _SearchingModel(BaseChatModel):
    """Asks for a tool the given number of times, then answers."""

    rounds: int

    @property
    def _llm_type(self):
        return "fake"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, *args, **kwargs):
        raise NotImplementedError

    def _stream(self, messages, *args, **kwargs):
        if sum(m.type == "tool" for m in messages) < self.rounds:
            call = {"name": "search", "args": "{}", "id": str(len(messages)), "index": 0}
            chunk = AIMessageChunk(content="", tool_call_chunks=[call])
        else:
            chunk = AIMessageChunk(content="Ala")
        yield ChatGenerationChunk(message=chunk)


@pytest.mark.parametrize(
    ("rounds", "last_event", "answers"), [(5, "done", [("Ala", 0)]), (6, "error", [])]
)
async def test_agent_out_of_steps_fails_instead_of_saving_an_empty_answer(
    sessions, rounds, last_event, answers
):
    @tool
    def search() -> str:
        """Search."""
        return "tekst"

    with (
        patch.object(chat_module, "chat_model", return_value=_SearchingModel(rounds=rounds)),
        patch.object(chat_module, "build_tools", return_value=[search]),
    ):
        async with sessions() as db:
            events = [_parse(e) async for e in await _start(db, None, agent=True)]
    assert [name for name, _ in events].count("tool") == 5
    assert events[-1][0] == last_event
    assert await _answers(sessions) == answers
