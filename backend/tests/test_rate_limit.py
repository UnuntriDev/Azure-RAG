"""Tests for who shares a rate limit bucket."""

import uuid
from unittest.mock import patch

from fastapi import Depends, FastAPI, Request
from httpx import ASGITransport, AsyncClient
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.auth import get_current_user
from app.rate_limit import limiter, rate_limit_key


def _request(forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "headers": headers, "client": ("10.0.0.1", 1234)})


def test_anonymous_clients_are_told_apart_behind_the_proxy():
    assert rate_limit_key(_request("1.1.1.1")) != rate_limit_key(_request("2.2.2.2"))


def test_client_cannot_pick_a_new_bucket_by_forging_the_header():
    assert rate_limit_key(_request("9.9.9.9, 1.1.1.1")) == rate_limit_key(_request("1.1.1.1"))


def test_address_without_a_proxy():
    assert rate_limit_key(_request()) == "ip:10.0.0.1"


async def test_each_user_has_one_bucket_across_documents():
    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    @app.post("/limited/{doc_id}")
    @limiter.limit("1/minute")
    async def limited(doc_id: str, request: Request, _: str = Depends(get_current_user)):
        return {}

    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())

    with (
        patch("app.auth.AUTH_ENABLED", True),
        patch(
            "app.auth.id_token.verify_oauth2_token", side_effect=lambda token, *_: {"sub": token}
        ),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:

            async def call(user: str, doc_id: str) -> int:
                headers = {"Authorization": f"Bearer {user}"}
                return (await ac.post(f"/limited/{doc_id}", headers=headers)).status_code

            assert await call(alice, "a") == 200
            assert await call(alice, "b") == 429
            assert await call(bob, "a") == 200
