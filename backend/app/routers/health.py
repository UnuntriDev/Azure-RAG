from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.schemas.health import HealthResponse, ReadinessResponse
from app.services import cache

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, status_code=200)
async def health() -> HealthResponse:
    """Liveness probe. Does not touch the DB, so an outage there does not restart the app."""
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadinessResponse, status_code=200)
async def readiness(response: Response, db: AsyncSession = Depends(get_db)) -> ReadinessResponse:
    """Readiness probe: 503 while PostgreSQL is unreachable or the Azure endpoints are not set,
    so a misconfigured revision never takes traffic. Redis is optional and never fails the probe."""
    pg_status = "ok"
    redis_status = "ok"
    settings = get_settings()
    azure_status = "ok"
    if not (settings.azure_openai_endpoint and settings.azure_search_endpoint):
        azure_status = "not_configured"
        response.status_code = 503

    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        pg_status = "unavailable"
        response.status_code = 503

    if cache._client is not None:
        try:
            await cache._client.ping()
        except Exception:
            redis_status = "unavailable"
    else:
        redis_status = "not_configured"

    healthy = pg_status == azure_status == "ok" and redis_status in ("ok", "not_configured")
    return ReadinessResponse(
        status="ok" if healthy else "degraded",
        postgres=pg_status,
        redis=redis_status,
        azure=azure_status,
    )
