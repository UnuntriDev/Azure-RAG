"""Ingestion worker: runs document jobs from a Redis queue.

Run: python -m app.worker

A job moves from QUEUE_KEY to PROCESSING_KEY and leaves it only when the work is finished,
so a job cut short by a crash is picked up again. While a worker runs a job it keeps renewing a
lease on it, and only a job without a lease is taken back, so workers can overlap during a deploy.
A job can still be delivered twice, which is safe: an indexed document is skipped.

Without Redis, routers/documents.py uses a FastAPI BackgroundTask instead.
"""

import asyncio
import uuid

import redis.asyncio as aioredis
import structlog
from redis.exceptions import RedisError

from app.config import get_settings
from app.logging_config import configure_logging
from app.observability.telemetry import setup_telemetry
from app.services import cache
from app.services.ingestion.indexer import ingest_document, set_status

QUEUE_KEY = "ingestion:queue"
PROCESSING_KEY = "ingestion:processing"
ATTEMPTS_KEY = "ingestion:attempts"
LEASE_KEY = "ingestion:lease:"  # + document id

MAX_ATTEMPTS = 3
MAX_BACKOFF = 60.0  # seconds

LEASE_SECONDS = 60  # how long the job of a dead worker waits
_RENEW_SECONDS = 15

_BLOCK_SECONDS = 5
# Must exceed _BLOCK_SECONDS: redis-py defaults to 5 s, so waiting on an empty queue would
# raise TimeoutError before Redis gets to answer.
_SOCKET_TIMEOUT = 10.0

logger = structlog.get_logger()


async def enqueue_ingestion(document_id: uuid.UUID) -> bool:
    """Push a document_id onto the Redis ingestion queue. Returns False if Redis unavailable."""
    if cache._client is None:
        return False
    try:
        await cache._client.lpush(QUEUE_KEY, str(document_id))
        return True
    except Exception:
        return False


async def _finish(client: aioredis.Redis, raw: str) -> None:
    async with client.pipeline(transaction=True) as pipe:
        pipe.lrem(PROCESSING_KEY, 0, raw)
        pipe.hdel(ATTEMPTS_KEY, raw)
        pipe.delete(LEASE_KEY + raw)
        await pipe.execute()


async def _requeue(client: aioredis.Redis, raw: str) -> None:
    async with client.pipeline(transaction=True) as pipe:
        pipe.lrem(PROCESSING_KEY, 0, raw)
        pipe.lpush(QUEUE_KEY, raw)
        pipe.delete(LEASE_KEY + raw)
        await pipe.execute()


async def _recover_unfinished(client: aioredis.Redis) -> None:
    """Put jobs whose worker died back at the front of the queue."""
    for raw in await client.lrange(PROCESSING_KEY, 0, -1):
        if not await client.exists(LEASE_KEY + raw):
            # The lease key is left alone: another worker may have just taken the job.
            async with client.pipeline(transaction=True) as pipe:
                pipe.lrem(PROCESSING_KEY, 0, raw)
                pipe.rpush(QUEUE_KEY, raw)
                await pipe.execute()
            logger.warning("task_recovered", document_id=raw)


async def _ingest_with_lease(client: aioredis.Redis, document_id: uuid.UUID) -> None:
    task = asyncio.create_task(ingest_document(document_id))
    while not (await asyncio.wait({task}, timeout=_RENEW_SECONDS))[0]:
        try:
            await client.set(f"{LEASE_KEY}{document_id}", "1", ex=LEASE_SECONDS)
        except RedisError as exc:
            logger.warning("lease_not_renewed", document_id=str(document_id), error=str(exc))
    await task


async def _process_one(client: aioredis.Redis, raw: str) -> None:
    try:
        document_id = uuid.UUID(raw)
    except ValueError:
        logger.error("invalid_task_payload", raw=raw)
        await _finish(client, raw)
        return

    log = logger.bind(document_id=raw)
    if not await client.set(LEASE_KEY + raw, "1", nx=True, ex=LEASE_SECONDS):
        # Stays in PROCESSING_KEY: the owner removes it, or it is recovered when the lease ends.
        log.info("task_owned_by_another_worker")
        return
    # Counted before the work starts, so a document that kills the process also runs out of tries.
    attempt = await client.hincrby(ATTEMPTS_KEY, raw, 1)
    try:
        if attempt > MAX_ATTEMPTS:
            log.error("task_gave_up", attempts=MAX_ATTEMPTS)
            await set_status(
                document_id,
                "failed",
                error_message="Przetwarzanie przerwano zbyt wiele razy. Wgraj plik ponownie.",
            )
        else:
            log.info("task_start", attempt=attempt)
            await _ingest_with_lease(client, document_id)
            log.info("task_done")
    except Exception:
        # ingest_document records its own failures, so what reaches us is a database outage.
        log.exception("task_interrupted", attempt=attempt)
        await _requeue(client, raw)
        await asyncio.sleep(min(5.0 * 2**attempt, MAX_BACKOFF))
        return
    await _finish(client, raw)


async def _consume(client: aioredis.Redis) -> None:
    backoff = 1.0
    while True:
        try:
            await _recover_unfinished(client)
            raw = await client.blmove(
                QUEUE_KEY, PROCESSING_KEY, timeout=_BLOCK_SECONDS, src="RIGHT", dest="LEFT"
            )
            backoff = 1.0
            if raw is not None:
                await _process_one(client, raw)
        except RedisError as exc:
            logger.warning("worker_redis_error", error=str(exc), retry_in=backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)


async def run_worker() -> None:
    configure_logging()
    settings = get_settings()
    setup_telemetry(settings.applicationinsights_connection_string)

    if not settings.redis_url:
        logger.error("worker_no_redis", detail="REDIS_URL is required for the worker process")
        return

    client = aioredis.from_url(
        settings.redis_url, decode_responses=True, socket_timeout=_SOCKET_TIMEOUT
    )
    try:
        # The indexer clears cached searches through this client once a document is indexed.
        await cache.init_redis(settings.redis_url)
        logger.info("worker_started", queue=QUEUE_KEY)
        await _consume(client)
    finally:
        await cache.close_redis()
        await client.aclose()
        logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(run_worker())
