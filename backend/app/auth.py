"""Google OAuth2 authentication via ID token verification.

Enable by setting GOOGLE_CLIENT_ID.
Leave it empty for local dev: every request is then allowed as anonymous.

Supports two credential sources (checked in order):
1. HttpOnly session cookie (set by POST /api/auth/login)
2. Authorization: Bearer <token> header (curl / Postman fallback)

Usage in routers:
    from app.auth import auth_deps
    router = APIRouter(prefix="/api/foo", dependencies=auth_deps())
"""

import time

import structlog
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.auth.exceptions import TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from starlette.concurrency import run_in_threadpool

from app.config import get_settings
from app.services.cache import is_revoked, revoke_token

logger = structlog.get_logger()

_s = get_settings()

AUTH_ENABLED: bool = bool(_s.google_client_id)

SESSION_COOKIE = "session"

_bearer = HTTPBearer(auto_error=False)


class _CachedCertsRequest(google_requests.Request):
    """google-auth downloads Google's certificates on every verification. This keeps them for an
    hour, and keeps using the last good copy while Google is unreachable."""

    _certs = None
    _refresh_at = 0.0

    def __call__(self, url, method="GET", **kwargs):
        if self._certs is not None and time.monotonic() < self._refresh_at:
            return self._certs
        try:
            response = super().__call__(url, method=method, timeout=5, **kwargs)
            if response.status != 200:
                raise TransportError(f"HTTP {response.status} from {url}")
        except TransportError as exc:
            logger.warning("google_certs_unavailable", error=str(exc))
            if self._certs is None:
                raise
            self._refresh_at = time.monotonic() + 60
            return self._certs
        self._certs = response
        self._refresh_at = time.monotonic() + 3600
        return response


_transport = _CachedCertsRequest()


async def _try_verify(token: str) -> dict | None:
    """Verify a Google ID token → claims, or None if it doesn't validate or was logged out. The
    single place that verifies tokens: the dependency, login and /me all go through here."""
    try:
        payload = await run_in_threadpool(
            id_token.verify_oauth2_token,
            token,
            _transport,
            _s.google_client_id,
        )
    except Exception:
        return None
    return None if await is_revoked(token) else payload


async def verify_id_token(token: str) -> dict:
    """Verify a token, raising HTTP 401 on failure. Used by the auth router."""
    payload = await _try_verify(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesja wygasła lub jest nieprawidłowa. Zaloguj się ponownie.",
        )
    return payload


def _tokens(request: Request, credentials: HTTPAuthorizationCredentials | None) -> list[str]:
    cookie = request.cookies.get(SESSION_COOKIE)
    bearer = credentials.credentials if credentials else None
    return [token for token in (cookie, bearer) if token]


async def end_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> None:
    """Refuse the caller's token until it expires, so a copy of it is useless after logout."""
    if not AUTH_ENABLED:
        return
    for token in _tokens(request, credentials):
        # Only verified tokens are stored, so strangers cannot fill the list with garbage.
        payload = await _try_verify(token)
        if payload is not None:
            await revoke_token(token, max(1, int(payload["exp"] - time.time()) + 1))


async def _verify_google_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    if not AUTH_ENABLED:
        return None
    # Try every credential source: a stale or expired cookie must not shadow a valid
    # Bearer header (curl/Postman) and vice-versa.
    candidates = _tokens(request, credentials)
    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Zaloguj się, aby kontynuować."
        )
    for token in candidates:
        payload = await _try_verify(token)
        if payload is not None:
            request.state.user_id = payload.get("sub")  # read by app/rate_limit.py
            return payload
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Sesja wygasła lub jest nieprawidłowa. Zaloguj się ponownie.",
    )


def owns(row, user_id: str | None) -> bool:
    """May this caller see or change `row`? The one access rule for user-owned rows.

    With auth off (no caller id) everything is visible. With auth on only the owner matches,
    so a row saved without an owner is visible to nobody.
    """
    return user_id is None or row.user_id == user_id


def auth_deps() -> list:
    """Returns [Depends(_verify_google_token)] when auth is enabled, else []."""
    if AUTH_ENABLED:
        return [Depends(_verify_google_token)]
    return []


async def get_current_user(
    payload: dict | None = Depends(_verify_google_token),
) -> str | None:
    """Returns the Google 'sub' claim (stable user ID), or None in local dev."""
    if payload is None:
        return None
    return payload.get("sub") or None
