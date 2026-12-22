"""Redis cache utilities.

Without REDIS_URL, or while Redis is unreachable, every call is a no-op and the app just runs
without a cache.
"""

import hashlib
import json
from typing import Any

import redis.asyncio as aioredis

_client: aioredis.Redis | None = None

SEARCH_TTL = 300  # seconds


async def init_redis(url: str) -> None:
    global _client
    if not url:
        return
    _client = aioredis.from_url(url, decode_responses=True)
    await _client.ping()  # raises if Redis is unreachable


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def get_cached(key: str) -> Any | None:
    if _client is None:
        return None
    try:
        raw = await _client.get(key)
        return json.loads(raw) if raw is not None else None
    except Exception:
        return None  # treat an unavailable Redis as a cache miss


async def set_cached(key: str, value: Any, ttl: int) -> None:
    if _client is None:
        return
    try:
        await _client.set(key, json.dumps(value), ex=ttl)
    except Exception:
        pass  # the cache is optional


async def invalidate_search_cache() -> int:
    """Delete all search result cache keys. Returns number of keys deleted."""
    if _client is None:
        return 0
    try:
        keys = []
        async for key in _client.scan_iter("search:*", count=200):
            keys.append(key)
        if keys:
            await _client.delete(*keys)
        return len(keys)
    except Exception:
        return 0


def search_key(
    model: str,
    question: str,
    *,
    user_id: str | None,
    doc_ids: list[str] | None,
    top_k: int,
    semantic: bool,
) -> str:
    """Cache key covering everything that changes the result, including whose search it is."""
    scope = sorted(doc_ids) if doc_ids is not None else None
    payload = json.dumps([model, question, user_id, scope, top_k, semantic])
    return f"search:{hashlib.sha256(payload.encode()).hexdigest()[:24]}"
