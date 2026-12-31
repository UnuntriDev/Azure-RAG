"""Migration environment and connection pool settings."""

import os
import subprocess
import sys
from pathlib import Path

from app.db.session import engine

BACKEND = Path(__file__).parent.parent


def test_alembic_accepts_percent_in_database_password():
    # A subprocess, because alembic's fileConfig would disable the loggers of this one.
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=BACKEND,
        env={**os.environ, "DATABASE_URL": "postgresql+asyncpg://rag:p%40ss%25@db:5432/rag"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_pools_of_a_whole_rollout_fit_in_postgres():
    processes = 2 * (3 + 1)  # old and new revision, each up to 3 replicas and a worker
    assert processes * (engine.pool.size() + engine.pool._max_overflow) <= 35
    assert engine.pool._recycle < 240  # Azure drops connections idle for 4 minutes
