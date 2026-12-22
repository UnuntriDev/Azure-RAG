"""Ingestion worker: runs document jobs from a Redis queue.

Run: python -m app.worker

A job moves from QUEUE_KEY to PROCESSING_KEY and leaves it only when the work is finished,
so a job cut short by a crash is picked up again. Ingestion uses deterministic chunk ids,
so running a job twice is safe.

Run a single worker: on start it takes back every unfinished job, including one that another
live worker is still processing.

Without Redis, routers/documents.py uses a FastAPI BackgroundTask instead.
"""

import asyncio
import uuid

import redis.asyncio as aioredis
import structlog
from redis.exceptions import RedisError

from app.config import get_settings
from app.logging_config import configure_logging
from app.services import cache
from app.services.ingestion.indexer import ingest_document, set_status

QUEUE_KEY = "ingestion:queue"
PROCESSING_KEY = "ingestion:processing"
ATTEMPTS_KEY = "ingestion:attempts"

MAX_ATTEMPTS = 3
MAX_BACKOFF = 60.0  # seconds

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
        pipe.lrem(PROCESSING_KEY, 1, raw)
        pipe.hdel(ATTEMPTS_KEY, raw)
        await pipe.execute()


async def _requeue(client: aioredis.Redis, raw: str) -> None:
    async with client.pipeline(transaction=True) as pipe:
        pipe.lrem(PROCESSING_KEY, 1, raw)
        pipe.lpush(QUEUE_KEY, raw)
        await pipe.execute()


async def _recover_unfinished(client: aioredis.Redis) -> None:
    """Put interrupted jobs back at the front of the queue."""
    count = 0
    while await client.lmove(PROCESSING_KEY, QUEUE_KEY, src="LEFT", dest="RIGHT"):
        count += 1
    if count:
        logger.warning("tasks_recovered", count=count)


async def _process_one(client: aioredis.Redis, raw: str) -> None:
    try:
        document_id = uuid.UUID(raw)
    except ValueError:
        logger.error("invalid_task_payload", raw=raw)
        await _finish(client, raw)
        return

    log = logger.bind(document_id=raw)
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
            await ingest_document(document_id)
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
    recover = True
    while True:
        try:
            if recover:
                await _recover_unfinished(client)
                recover = False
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
            recover = True


async def run_worker() -> None:
    configure_logging()
    settings = get_settings()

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
