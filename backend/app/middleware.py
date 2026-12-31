"""Per-request correlation id and access log, security headers, and request checks that must run
before the body is read."""

import re
import time
import uuid

import structlog
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

logger = structlog.get_logger()


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds HSTS + security headers. Optionally redirects HTTP → HTTPS."""

    def __init__(self, app, redirect: bool = False):
        super().__init__(app)
        self.redirect = redirect

    async def dispatch(self, request: Request, call_next):
        if self.redirect:
            proto = request.headers.get("x-forwarded-proto", request.url.scheme)
            if proto == "http":
                url = request.url.replace(scheme="https")
                return RedirectResponse(url=str(url), status_code=301)

        response = await call_next(request)
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response


_CORRELATION_ID = re.compile(r"[\w.-]{1,64}", re.ASCII)


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # It is stored in a 64-character column and written to every log line.
        correlation_id = request.headers.get("X-Correlation-ID", "")
        if not _CORRELATION_ID.fullmatch(correlation_id):
            correlation_id = str(uuid.uuid4())

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            correlation_id=correlation_id,
            method=request.method,
            path=request.url.path,
        )

        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("request_failed")
            raise

        response.headers["X-Correlation-ID"] = correlation_id
        logger.info(
            "request_completed",
            status_code=response.status_code,
            latency_ms=int((time.perf_counter() - start) * 1000),
        )
        return response


# The documents router builds its upload route from these: the size limit applies to that path.
DOCUMENTS_PREFIX = "/api/documents"
UPLOAD_ROUTE = "/upload"
UPLOAD_PATH = DOCUMENTS_PREFIX + UPLOAD_ROUTE
MAX_JSON_BYTES = 1024 * 1024  # every request but the upload is a small JSON body


def upload_too_large(max_upload_mb: int) -> str:
    return f"Plik przekracza limit {max_upload_mb} MB."


class BodySizeLimitMiddleware:
    """Refuses an oversized body. FastAPI reads and parses the whole body before the endpoint and
    its auth run, so without this anyone could fill the disk or the memory."""

    def __init__(self, app, max_upload_mb: int):
        self.app = app
        # 1 MB on top for the multipart framing; the upload endpoint checks the file itself.
        self.max_upload_bytes = (max_upload_mb + 1) * 1024 * 1024
        self.upload_detail = upload_too_large(max_upload_mb)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        if scope["path"] == UPLOAD_PATH:
            max_bytes, detail = self.max_upload_bytes, self.upload_detail
        else:
            max_bytes, detail = MAX_JSON_BYTES, "Żądanie jest zbyt duże."

        length = Headers(scope=scope).get("content-length", "")
        if length.isdecimal() and int(length) > max_bytes:
            response = JSONResponse({"detail": detail}, status_code=413)
            return await response(scope, receive, send)

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > max_bytes:
                # FastAPI passes an HTTPException raised while it reads the body on as is.
                raise HTTPException(status_code=413, detail=detail)
            return message

        await self.app(scope, limited_receive, send)


class OriginCheckMiddleware:
    """Stops other websites from changing data with the user's cookie. SameSite=None sends the
    cookie along from any site, and CORS does not block simple POSTs or uploads."""

    def __init__(self, app, allowed_origins: list[str]):
        self.app = app
        self.allowed_origins = allowed_origins

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = Headers(scope=scope).get("origin")
            if origin is not None and origin not in self.allowed_origins:
                response = JSONResponse(
                    {"detail": "Żądanie z niedozwolonej strony."}, status_code=403
                )
                return await response(scope, receive, send)
        await self.app(scope, receive, send)
