"""Tests for the Redis-based ingestion queue (app.worker)."""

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

        async def ingest(_):
            seen.append(await redis.lrange(worker.PROCESSING_KEY, 0, -1))

        await _run_until_idle(redis, ingest)
        assert seen == [[doc_id]]
        assert await _is_empty(redis)

    async def test_job_left_by_a_killed_worker_is_processed(self, redis):
        doc_id = uuid.uuid4()
        await redis.lpush(worker.PROCESSING_KEY, str(doc_id))
        ingest = AsyncMock()

        await _run_until_idle(redis, ingest)
        ingest.assert_awaited_once_with(doc_id)
        assert await _is_empty(redis)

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
            patch.object(redis, "lmove", down),
            patch.object(redis, "blmove", down),
            patch.object(worker.asyncio, "sleep", sleep),
            pytest.raises(_Idle),
        ):
            await worker._consume(redis)
        assert delays == [1.0, 2.0, 4.0, 8.0]
