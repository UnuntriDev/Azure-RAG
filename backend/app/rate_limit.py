"""Shared slowapi Limiter instance: one bucket per signed-in user, else per client address.

With REDIS_URL set all replicas share the counters. Without it, or while Redis is unreachable,
each process counts on its own.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request

from app.config import get_settings


def rate_limit_key(request: Request) -> str:
    # Set by app/auth.py, whose dependency runs before the limit is checked.
    user_id = getattr(request.state, "user_id", None)
    if user_id:
        return f"user:{user_id}"
    # The proxy appends the address it saw, so only the last entry is not the client's own claim.
    # shortcut: assumes exactly one proxy, count the hops if a gateway or CDN is put in front
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    return f"ip:{forwarded.rsplit(',', 1)[-1].strip() or get_remote_address(request)}"


_redis_url = get_settings().redis_url

limiter = Limiter(
    key_func=rate_limit_key,
    # By default the bucket is the URL, so each document id would get a limit of its own.
    key_style="endpoint",
    storage_uri=_redis_url or "memory://",
    # slowapi calls Redis synchronously on the event loop, so an unreachable one must fail fast.
    storage_options={"socket_timeout": 1, "socket_connect_timeout": 1} if _redis_url else {},
    in_memory_fallback_enabled=True,
)

CHAT_LIMIT = "10/minute"
QUERY_LIMIT = "20/minute"
UPLOAD_LIMIT = "5/minute"
ANALYZE_LIMIT = "5/minute"
FILE_LIMIT = "30/minute"
