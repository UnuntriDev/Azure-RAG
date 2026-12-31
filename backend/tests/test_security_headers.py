"""Tests for SecurityHeadersMiddleware."""

from httpx import AsyncClient


async def test_security_headers_present(client: AsyncClient):
    """All security headers added to every response."""
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in resp.headers["Permissions-Policy"]


async def test_https_redirect_when_enabled():
    """When redirect=True and x-forwarded-proto is http, return 301."""
    from httpx import ASGITransport
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    from app.middleware import SecurityHeadersMiddleware

    async def homepage(request):
        return PlainTextResponse("ok")

    test_app = Starlette(routes=[Route("/", homepage)])
    test_app.add_middleware(SecurityHeadersMiddleware, redirect=True)

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/", headers={"x-forwarded-proto": "http"}, follow_redirects=False)
        assert resp.status_code == 301
        assert resp.headers["location"].startswith("https://")

        resp2 = await ac.get("/", headers={"x-forwarded-proto": "https"})
        assert resp2.status_code == 200
