# ── Stage 1: build ──────────────────────────────────────────────────────────
# A named stage, because Dependabot updates FROM lines.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.12-slim AS builder

COPY --from=uv /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY . .
# tiktoken downloads its vocabulary on first use, which fails in a network without outbound access.
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken
RUN /opt/venv/bin/python -c "from app.services.tokenizer import encode; encode('x')"

# ── Stage 2: runtime ───────────────────────────────────────────────────────
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app /app
COPY --from=builder /opt/tiktoken /opt/tiktoken

RUN groupadd -r app && useradd -r -g app -s /sbin/nologin app
USER app

EXPOSE 8000
# Only the ingress can reach this port. Trust its private ranges, not "*": with "*" uvicorn takes the
# leftmost X-Forwarded-For entry, which the client can forge.
ENV FORWARDED_ALLOW_IPS=127.0.0.1,10.0.0.0/8,100.64.0.0/10,172.16.0.0/12,192.168.0.0/16,fc00::/7
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
