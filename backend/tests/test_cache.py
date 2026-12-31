"""Tests for cache invalidation and logged-out sessions."""

from unittest.mock import patch

from fakeredis import FakeAsyncRedis

from app.services.cache import (
    invalidate_search_cache,
    is_revoked,
    revoke_token,
    search_version,
)


async def test_invalidating_one_user_leaves_the_others_cached():
    with patch("app.services.cache._client", FakeAsyncRedis(decode_responses=True)):
        before = await search_version("alice"), await search_version("bob")
        await invalidate_search_cache("alice")
        assert await search_version("alice") != before[0]
        assert await search_version("bob") == before[1]


async def test_no_redis_means_no_cache():
    with patch("app.services.cache._client", None):
        await invalidate_search_cache("alice")
        assert await search_version("alice") == 0


async def test_logout_reaches_other_replicas_and_expires_with_the_token():
    redis = FakeAsyncRedis(decode_responses=True)
    with patch("app.services.cache._client", redis):
        with patch("app.services.cache._revoked", set()):
            await revoke_token("header.payload.signature", ttl=60)
        with patch("app.services.cache._revoked", set()):  # another replica
            assert await is_revoked("header.payload.signature")
            # The same token with its signature written differently.
            assert await is_revoked("header.payload.signature=")
            assert not await is_revoked("header.other.signature")
        (key,) = await redis.keys("revoked:*")
        assert 0 < await redis.ttl(key) <= 60
