"""Tests for the Redis-based ingestion queue (app.worker)."""

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app import worker
from app.worker import QUEUE_KEY, enqueue_ingestion


class TestEnqueueIngestion:
    async def test_returns_false_when_redis_unavailable(self):
        with patch("app.services.cache._client", None):
            result = await enqueue_ingestion(uuid.uuid4())
        assert result is False

    async def test_pushes_to_queue_when_redis_available(self):
        mock_client = AsyncMock()
        with patch("app.services.cache._client", mock_client):
            doc_id = uuid.uuid4()
            result = await enqueue_ingestion(doc_id)

        assert result is True
        mock_client.lpush.assert_awaited_once_with(QUEUE_KEY, str(doc_id))

    async def test_returns_false_on_redis_error(self):
        mock_client = AsyncMock()
        mock_client.lpush.side_effect = ConnectionError("gone")
        with patch("app.services.cache._client", mock_client):
            result = await enqueue_ingestion(uuid.uuid4())
        assert result is False


@pytest.fixture()
def redis():
    return fakeredis.FakeAsyncRedis(decode_responses=True)


async def _run_until_idle(redis, ingest, **patches):
    """Run the consumer until its queue is empty, without real waiting."""
    sleep = AsyncMock()
    with (
        patch.object(worker, "ingest_document", ingest),
        patch.object(worker, "set_status", patches.get("set_status", AsyncMock())),
        patch.object(worker, "_sweep", AsyncMock()),
        patch.object(worker.asyncio, "sleep", sleep),
        patch.object(redis, "blmove", _stop_when_empty(redis)),
        pytest.raises(_Idle),
    ):
        await worker._consume(redis)
    return sleep


class _Idle(Exception):
    pass


def _stop_when_empty(redis):
    async def blmove(first, second, timeout, src, dest):
        raw = await redis.lmove(first, second, src=src, dest=dest)
        if raw is None:
            raise _Idle
        return raw

    return blmove


async def _is_empty(redis) -> bool:
    return not await redis.exists(worker.QUEUE_KEY, worker.PROCESSING_KEY, worker.ATTEMPTS_KEY)


class TestConsume:
    async def test_job_stays_recorded_until_it_is_done(self, redis):
        doc_id = str(uuid.uuid4())
        await redis.lpush(worker.QUEUE_KEY, doc_id)
        seen = []

        async def ingest(_, **__):
            seen.append(await redis.lrange(worker.PROCESSING_KEY, 0, -1))

        await _run_until_idle(redis, ingest)
        assert seen == [[doc_id]]
        assert await _is_empty(redis)

    async def test_job_left_by_a_killed_worker_is_processed(self, redis):
        doc_id = uuid.uuid4()
        await redis.lpush(worker.PROCESSING_KEY, str(doc_id))
        ingest = AsyncMock()

        await _run_until_idle(redis, ingest)
        ingest.assert_awaited_once_with(doc_id, retry_transient=True)
        assert await _is_empty(redis)

    async def test_job_of_a_live_worker_is_left_alone(self, redis):
        """During a rolling deploy the new worker starts while the old one is still busy."""
        doc_id = uuid.uuid4()
        await redis.lpush(worker.QUEUE_KEY, str(doc_id))
        new_worker_ingest = AsyncMock()

        async def ingest(_, **__):
            await asyncio.wait_for(asyncio.shield(renewed.wait()), 5)
            await _run_until_idle(redis, new_worker_ingest)

        renewed = asyncio.Event()
        real_set = redis.set

        async def set_(key, *args, nx=False, **kwargs):
            # The first lease runs out at once, so only its renewal can protect the job.
            result = await real_set(key, *args, nx=nx, **kwargs)
            if nx:
                await redis.delete(key)
            else:
                renewed.set()
            return result

        with (
            patch.object(worker, "_RENEW_SECONDS", 0.01),
            patch.object(redis, "set", set_),
        ):
            await _run_until_idle(redis, ingest)
        new_worker_ingest.assert_not_awaited()
        assert await _is_empty(redis)

    async def test_second_delivery_of_a_running_job_is_not_started(self, redis):
        raw = str(uuid.uuid4())
        await redis.set(worker.LEASE_KEY + raw, "1")
        await redis.lpush(worker.PROCESSING_KEY, raw)
        ingest = AsyncMock()
        with patch.object(worker, "ingest_document", ingest):
            await worker._process_one(redis, raw)
        ingest.assert_not_awaited()
        assert await redis.lrange(worker.PROCESSING_KEY, 0, -1) == [raw]

    async def test_database_outage_does_not_lose_the_job(self, redis):
        doc_id = uuid.uuid4()
        await redis.lpush(worker.QUEUE_KEY, str(doc_id))
        ingest = AsyncMock(side_effect=[OSError("db down"), None])

        await _run_until_idle(redis, ingest)
        assert ingest.await_count == 2
        assert await _is_empty(redis)

    async def test_document_that_keeps_killing_the_worker_is_marked_failed(self, redis):
        doc_id = uuid.uuid4()
        await redis.lpush(worker.PROCESSING_KEY, str(doc_id))
        await redis.hset(worker.ATTEMPTS_KEY, str(doc_id), worker.MAX_ATTEMPTS)
        ingest, set_status = AsyncMock(), AsyncMock()

        await _run_until_idle(redis, ingest, set_status=set_status)
        ingest.assert_not_awaited()
        assert set_status.await_args.args == (doc_id, "failed")
        assert await _is_empty(redis)

    async def test_waits_longer_after_each_redis_error(self, redis):
        delays = []

        async def sleep(seconds):
            delays.append(seconds)
            if len(delays) == 4:
                raise _Idle

        down = AsyncMock(side_effect=RedisConnectionError("down"))
        with (
            patch.object(redis, "lrange", down),
            patch.object(redis, "blmove", down),
            patch.object(worker, "_sweep", AsyncMock()),
            patch.object(worker.asyncio, "sleep", sleep),
            pytest.raises(_Idle),
        ):
            await worker._consume(redis)
        assert delays == [1.0, 2.0, 4.0, 8.0]


async def test_lost_job_is_queued_again_once(redis, session_factory, db_session):
    """Redis restarted, or the API died before queueing: the document would spin forever."""
    from datetime import UTC, datetime, timedelta

    from app.db.models import Document
    from app.services.ingestion import indexer

    long_ago = datetime.now(UTC) - timedelta(hours=1)
    lost, queued, fresh, done = (uuid.uuid4() for _ in range(4))
    db_session.add_all(
        [
            Document(id=lost, filename="a", status="pending", updated_at=long_ago),
            Document(id=queued, filename="b", status="processing", updated_at=long_ago),
            Document(id=fresh, filename="c", status="pending"),
            Document(id=done, filename="d", status="indexed", updated_at=long_ago),
        ]
    )
    await db_session.commit()
    await redis.lpush(worker.PROCESSING_KEY, str(queued))

    with patch.object(indexer, "SessionLocal", session_factory):
        await worker._requeue_lost(redis)
        await worker._requeue_lost(redis)
    assert await redis.lrange(worker.QUEUE_KEY, 0, -1) == [str(lost)]


async def test_old_logs_are_deleted_and_conversations_kept(session_factory, db_session):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import func, select

    from app.db.models import Conversation, QueryLog, Trace

    old = datetime.now(UTC) - timedelta(days=100)
    for created_at in (old, datetime.now(UTC)):
        db_session.add_all(
            [
                Conversation(title="rozmowa", created_at=created_at, updated_at=created_at),
                QueryLog(
                    question="q",
                    answer="a",
                    sources=[],
                    prompt_version="v1",
                    latency_ms=1,
                    created_at=created_at,
                ),
                Trace(
                    kind="rag",
                    question="q",
                    prompt_version="v1",
                    spans=[],
                    total_ms=1,
                    created_at=created_at,
                ),
            ]
        )
    await db_session.commit()

    with patch.object(worker, "SessionLocal", session_factory):
        await worker._delete_old_logs(90)
    counts = [
        await db_session.scalar(select(func.count()).select_from(model))
        for model in (Conversation, QueryLog, Trace)
    ]
    assert counts == [2, 1, 1]


async def test_stop_finishes_the_job_in_hand_and_takes_no_other(redis):
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    await redis.lpush(worker.QUEUE_KEY, first, second)
    stop = asyncio.Event()
    done = []

    async def ingest(document_id, **_):
        stop.set()  # the signal arrives while the file is being indexed
        await asyncio.sleep(0)
        done.append(str(document_id))

    with (
        patch.object(worker, "ingest_document", ingest),
        patch.object(worker, "_sweep", AsyncMock()),
    ):
        await worker._consume(redis, stop)
    assert done == [first]
    assert await redis.lrange(worker.QUEUE_KEY, 0, -1) == [second]
    assert await redis.lrange(worker.PROCESSING_KEY, 0, -1) == []
