"""Tests for the SSE chat stream: what gets saved, when, and what the client is told."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Conversation, Message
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
def sessions(_engine):
    factory = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)
    with (
        patch.object(chat_module, "SessionLocal", factory),
        patch.object(chat_module, "hybrid_search", AsyncMock(return_value=[CHUNK])),
        patch.object(chat_module.limiter, "enabled", False),
    ):
        yield factory


async def _start(db, tokens, conversation_id=None):
    """Call the endpoint in classic RAG mode and return its event iterator."""
    openai = MagicMock()
    openai.chat.completions.create = AsyncMock(return_value=tokens)
    response = await chat_module.chat(
        request=MagicMock(),
        req=ChatRequest(question="Pytanie?", agent=False, conversation_id=conversation_id),
        db=db,
        search=MagicMock(),
        openai_client=openai,
        settings=MagicMock(),
        user_id=None,
    )
    return response.body_iterator


def _token(text):
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])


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
            names.append(_parse(event)[0])
            if names[-1] == "done":
                assert await _answers(sessions) == [("Ala ma", 1)]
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
