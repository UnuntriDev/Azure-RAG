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

# shortcut: a logout without Redis is known only to this process and lost on restart,
# set REDIS_URL when running more than one replica
_revoked: set[str] = set()


async def init_redis(url: str) -> None:
    global _client
    if not url:
        return
    # Every signed-in request asks Redis about its session, so a hung Redis must fail fast.
    _client = aioredis.from_url(
        url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
    )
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


def _revoked_key(token: str) -> str:
    # Only the signed part: the signature can be re-encoded into a different, still valid string.
    signed_part = token.rsplit(".", 1)[0]
    return f"revoked:{hashlib.sha256(signed_part.encode()).hexdigest()}"


async def revoke_token(token: str, ttl: int) -> None:
    """Refuse this session token from now on. `ttl` is the time left until it expires."""
    key = _revoked_key(token)
    _revoked.add(key)
    await set_cached(key, True, ttl)


async def is_revoked(token: str) -> bool:
    """While Redis is unreachable only this replica's own logouts are known."""
    key = _revoked_key(token)
    return key in _revoked or await get_cached(key) is not None


def _version_key(user_id: str | None) -> str:
    return f"search-version:{user_id or ''}"


async def search_version(user_id: str | None) -> int:
    """Part of every search cache key. Read it before searching: a result computed while the
    documents changed is then stored under the old number and never served."""
    return int(await get_cached(_version_key(user_id)) or 0)


async def invalidate_search_cache(user_id: str | None) -> None:
    """Drop one user's cached searches by moving them to a new version; the old keys expire."""
    if _client is None:
        return
    try:
        await _client.incr(_version_key(user_id))
    except Exception:
        pass  # the cache is optional


def search_key(
    model: str,
    question: str,
    *,
    user_id: str | None,
    doc_ids: list[str] | None,
    top_k: int,
    semantic: bool,
    version: int = 0,
) -> str:
    """Cache key covering everything that changes the result, including whose search it is."""
    scope = sorted(doc_ids) if doc_ids is not None else None
    payload = json.dumps([model, question, user_id, scope, top_k, semantic, version])
    return f"search:{hashlib.sha256(payload.encode()).hexdigest()[:24]}"
