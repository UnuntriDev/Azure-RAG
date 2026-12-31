"""Tests for the checks that run before a request body is read."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, File, UploadFile
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.middleware import BodySizeLimitMiddleware, OriginCheckMiddleware

MB = 1024 * 1024
OUR_SITE = "https://app.example.com"


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _upload_app() -> FastAPI:
    app = FastAPI()

    @app.post("/api/documents/upload")
    async def upload(file: UploadFile = File(...)):
        return {"size": file.size}

    app.add_middleware(BodySizeLimitMiddleware, max_upload_mb=1)
    return app


async def test_oversized_content_length_is_refused_without_reading():
    sent = []

    async def receive():
        pytest.fail("the body was read")

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/documents/upload",
        "headers": [(b"content-length", str(100 * MB).encode())],
    }
    await BodySizeLimitMiddleware(_upload_app(), max_upload_mb=1)(scope, receive, send)
    assert sent[0]["status"] == 413


async def test_chunked_body_is_cut_off_at_the_cap():
    chunks_read = 0

    async def body():
        nonlocal chunks_read
        yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
        for _ in range(20):
            chunks_read += 1
            yield b"a" * MB

    async with _client(_upload_app()) as ac:
        resp = await ac.post(
            "/api/documents/upload",
            content=body(),
            headers={"Content-Type": "multipart/form-data; boundary=x"},
        )
    assert resp.status_code == 413
    assert chunks_read < 5


async def test_only_the_upload_may_be_large():
    """Any other body is JSON, parsed in memory before auth runs."""
    app = _upload_app()

    @app.post("/api/chat")
    async def chat(body: list):
        return {}

    async with _client(app) as ac:
        resp = await ac.post("/api/chat", content=b"[" + b"{}," * 400_000 + b"{}]")
    assert resp.status_code == 413


async def test_file_of_exactly_the_limit_passes():
    async with _client(_upload_app()) as ac:
        resp = await ac.post("/api/documents/upload", files={"file": ("a.txt", b"a" * MB)})
    assert resp.json() == {"size": MB}


@pytest.mark.parametrize(
    ("method", "origin", "status"),
    [
        ("POST", "https://evil.example", 403),
        ("DELETE", "null", 403),
        ("POST", OUR_SITE, 200),
        ("POST", None, 200),
        ("GET", "https://evil.example", 200),
    ],
)
async def test_other_sites_cannot_change_data(method, origin, status):
    app = FastAPI()

    @app.api_route("/", methods=["GET", "POST", "DELETE"])
    async def endpoint():
        return {}

    app.add_middleware(OriginCheckMiddleware, allowed_origins=[OUR_SITE])
    async with _client(app) as ac:
        resp = await ac.request(method, "/", headers={"Origin": origin} if origin else {})
    assert resp.status_code == status


def _settings(cors_origins: list[str]) -> MagicMock:
    return MagicMock(
        cors_origins_list=cors_origins,
        max_upload_mb=1,
        https_redirect=False,
        applicationinsights_connection_string="",
    )


def test_wildcard_cors_with_auth_refuses_to_start():
    with (
        patch("app.main.AUTH_ENABLED", True),
        patch("app.main.get_settings", return_value=_settings(["*"])),
        pytest.raises(RuntimeError, match="CORS_ORIGINS"),
    ):
        create_app()


async def test_app_refuses_foreign_origins_and_big_bodies_with_auth_on():
    with (
        patch("app.main.AUTH_ENABLED", True),
        patch("app.main.get_settings", return_value=_settings([OUR_SITE])),
    ):
        app = create_app()
    async with _client(app) as ac:
        foreign = await ac.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
        big = await ac.post(
            "/api/auth/login", content=b"a" * (3 * MB), headers={"Origin": OUR_SITE}
        )
    assert foreign.status_code == 403
    assert big.status_code == 413
    # Without this header the browser hides the message from our own frontend.
    assert big.headers["Access-Control-Allow-Origin"] == OUR_SITE


@pytest.mark.parametrize("sent", ["x" * 65, "a b", "zażółć", ""])
async def test_unusable_correlation_id_is_replaced(sent):
    """It goes into a 64-character column: a longer one would fail the save of the whole answer."""
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    from app.middleware import CorrelationIdMiddleware

    app = Starlette(routes=[Route("/", lambda _: PlainTextResponse("ok"))])
    app.add_middleware(CorrelationIdMiddleware)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        kept = await client.get("/", headers={"X-Correlation-ID": "abc-123.DEF_4"})
        replaced = await client.get("/", headers={"X-Correlation-ID": sent.encode()})
    assert kept.headers["X-Correlation-ID"] == "abc-123.DEF_4"
    assert len(replaced.headers["X-Correlation-ID"]) == 36


def test_nul_is_removed_from_a_question():
    from app.schemas.chat import ChatRequest

    assert ChatRequest(question="a\x00b").question == "ab"
