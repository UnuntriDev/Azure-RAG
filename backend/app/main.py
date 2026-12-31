import asyncio
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.auth import AUTH_ENABLED
from app.config import Settings, get_settings
from app.db.session import engine
from app.logging_config import configure_logging
from app.middleware import (
    BodySizeLimitMiddleware,
    CorrelationIdMiddleware,
    OriginCheckMiddleware,
    SecurityHeadersMiddleware,
)
from app.observability.telemetry import setup_telemetry
from app.rate_limit import limiter
from app.routers import auth_routes, chat, documents, health, prompts, query, traces
from app.services.cache import close_redis, init_redis
from app.services.ingestion.embedder import make_openai_client
from app.services.ingestion.indexer import fail_stale_documents
from app.services.storage.blob import make_blob_service_client
from app.services.storage.search import ensure_index, make_index_client, make_search_client

logger = structlog.get_logger()


async def _prepare_search_index(settings: Settings) -> None:
    """Searches filter by owner, which fails on an index created without that field."""
    if not settings.azure_search_endpoint:
        return
    client = make_index_client(settings)
    try:
        await asyncio.wait_for(ensure_index(client, settings.azure_search_index_name), timeout=15)
    except Exception as exc:
        logger.warning("search_index_not_ready", error=str(exc))
    finally:
        await client.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings = get_settings()

    ai_ok = setup_telemetry(settings.applicationinsights_connection_string)

    redis_ok = False
    try:
        await init_redis(settings.redis_url)
        redis_ok = bool(settings.redis_url)
    except Exception:
        pass  # Redis is optional

    await _prepare_search_index(settings)
    if not settings.redis_url:  # with Redis the worker queues lost jobs again
        try:
            await fail_stale_documents()
        except Exception:
            logger.exception("stale_documents_not_marked")

    blob_client = make_blob_service_client(settings)
    search_client = make_search_client(settings)
    openai_client = make_openai_client(settings)
    app.state.blob_client = blob_client
    app.state.search_client = search_client
    app.state.openai_client = openai_client

    if not AUTH_ENABLED:
        logger.warning("auth_disabled", reason="GOOGLE_CLIENT_ID is empty: the whole API is public")
    elif not settings.session_secret:
        logger.warning("session_secret_missing", effect="sessions end when this process restarts")
    logger.info("startup", auth_enabled=AUTH_ENABLED, redis=redis_ok, app_insights=ai_ok)
    yield
    await openai_client.close()
    await search_client.close()
    await blob_client.close()
    await close_redis()
    await engine.dispose()
    logger.info("shutdown")


def _trace_requests(app: FastAPI) -> None:
    """Has to run before startup: by then the middleware stack is built and stays as it is."""
    import opentelemetry.instrumentation.fastapi as otel_fastapi

    route_details = otel_fastapi._get_route_details

    def safe_route_details(scope):
        # shortcut: 0.61b0 reads `.path` from FastAPI's included routers, which have none, when a
        # request matches a path but not its method. Every CORS preflight is one, and got a 500.
        # Remove once the instrumentation handles it.
        try:
            return route_details(scope)
        except AttributeError:
            return None

    otel_fastapi._get_route_details = safe_route_details
    # Without exclude_spans every streamed piece of an answer would be a span of its own.
    otel_fastapi.FastAPIInstrumentor.instrument_app(app, exclude_spans=["receive", "send"])


def create_app() -> FastAPI:
    settings = get_settings()
    if AUTH_ENABLED and "*" in settings.cors_origins_list:
        raise RuntimeError("CORS_ORIGINS=* is not allowed with GOOGLE_CLIENT_ID set: list origins")
    app = FastAPI(
        title="Azure RAG Knowledge Assistant",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    # The last one added runs first, so CORS headers and the access log cover refusals too.
    app.add_middleware(BodySizeLimitMiddleware, max_upload_mb=settings.max_upload_mb)
    if AUTH_ENABLED:
        app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.cors_origins_list)
    app.add_middleware(SlowAPIMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, redirect=settings.https_redirect)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router, prefix="/api")
    app.include_router(auth_routes.router)
    app.include_router(documents.router)
    app.include_router(query.router)
    app.include_router(chat.router)
    app.include_router(prompts.router)
    app.include_router(traces.router)

    if settings.applicationinsights_connection_string:
        _trace_requests(app)
    return app


app = create_app()
