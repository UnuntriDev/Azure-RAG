"""Tests for /api/health and /api/ready endpoints."""

from unittest.mock import AsyncMock

from httpx import AsyncClient


async def test_liveness(client: AsyncClient):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_readiness_ok(client: AsyncClient):
    resp = await client.get("/api/ready")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["postgres"] == "ok"
    assert data["redis"] in ("ok", "not_configured")


async def test_readiness_fails_without_postgres(client: AsyncClient):
    """The Container App readiness probe relies on the status code, not the body."""
    from app.db.session import get_db

    broken = AsyncMock()
    broken.execute.side_effect = ConnectionError("postgres down")
    client._transport.app.dependency_overrides[get_db] = lambda: broken

    resp = await client.get("/api/ready")
    assert resp.status_code == 503
    assert resp.json()["postgres"] == "unavailable"
