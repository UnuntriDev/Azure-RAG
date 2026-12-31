"""Async SQLAlchemy engine + session dependency."""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

_settings = get_settings()

# asyncpg needs ssl via connect_args, not ?sslmode= in the URL.
_connect_args = {"ssl": "require"} if _settings.db_ssl_require else {}

# The server leaves about 35 connections to the app. A rollout runs old and new revisions together:
# 2 x (3 replicas with at most 4 connections each + 3 workers that use 1 at a time) = 30.
_POOL_SIZE = 2
_MAX_OVERFLOW = 2
# Azure silently drops connections idle for 4 minutes, so none may get that old.
_POOL_RECYCLE_SECONDS = 180

engine = create_async_engine(
    _settings.database_url,
    echo=False,
    hide_parameters=True,  # a failed statement would log, and report, the user's text
    pool_pre_ping=True,
    pool_size=_POOL_SIZE,
    max_overflow=_MAX_OVERFLOW,
    pool_recycle=_POOL_RECYCLE_SECONDS,
    connect_args=_connect_args,
)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: one session per request."""
    async with SessionLocal() as session:
        yield session
