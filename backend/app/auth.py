"""Google sign-in. A verified Google ID token is exchanged at login for our own session token.

Enable by setting GOOGLE_CLIENT_ID.
Leave it empty for local dev: every request is then allowed as anonymous.

Supports two credential sources (checked in order):
1. HttpOnly session cookie (set by POST /api/auth/login)
2. Authorization: Bearer <token> header (curl / Postman fallback): a session token, or a Google
   ID token, which lasts an hour

Usage in routers:
    from app.auth import auth_deps
    router = APIRouter(prefix="/api/foo", dependencies=auth_deps())
"""

import base64
import hashlib
import hmac
import json
import secrets
import time

import structlog
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.auth.exceptions import TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from sqlalchemy import Select, select
from starlette.concurrency import run_in_threadpool

from app.config import get_settings
from app.services.cache import is_revoked, revoke_token

logger = structlog.get_logger()

_s = get_settings()

AUTH_ENABLED: bool = bool(_s.google_client_id)

SESSION_COOKIE = "session"
# A Google ID token lasts one hour and cannot be renewed without the user, hence our own token.
SESSION_SECONDS = 12 * 3600
_SESSION_CLAIMS = ("sub", "name", "email", "email_verified", "picture")

_SECRET = (_s.session_secret or secrets.token_urlsafe(32)).encode()
_ALLOWED = frozenset(e.strip().lower() for e in _s.allowed_emails.split(",") if e.strip())


def is_allowed(claims: dict) -> bool:
    """With an allow-list, only its addresses and domains get in. Checked on every request, so
    removing someone takes effect at once."""
    if not _ALLOWED:
        return True
    if not claims.get("email_verified"):  # an address Google has not checked proves nothing
        return False
    email = str(claims.get("email", "")).lower()
    return email in _ALLOWED or "@" + email.rpartition("@")[2] in _ALLOWED


def _sign(body: str) -> str:
    return hmac.new(_SECRET, body.encode(), hashlib.sha256).hexdigest()


def issue_session(claims: dict) -> str:
    """The session token: who signed in and until when, signed so it cannot be altered."""
    session = {key: claims.get(key, "") for key in _SESSION_CLAIMS}
    session["exp"] = int(time.time()) + SESSION_SECONDS
    body = base64.urlsafe_b64encode(json.dumps(session).encode()).decode()
    return f"{body}.{_sign(body)}"


def _read_session(token: str) -> dict | None:
    body, _, signature = token.rpartition(".")
    # As bytes: comparing strings raises on a non-ASCII cookie.
    if not hmac.compare_digest(signature.encode(), _sign(body).encode()):
        return None
    claims = json.loads(base64.urlsafe_b64decode(body))
    return claims if claims["exp"] > time.time() else None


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


async def google_id_token_claims(token: str) -> dict | None:
    """Claims of a Google ID token issued for this app, or None."""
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


async def _try_verify(token: str) -> dict | None:
    """Claims of a session token or a Google ID token, or None if it doesn't validate, was logged
    out or is not on the allow-list. The dependency, logout and /me all go through here."""
    payload = _read_session(token)
    if payload is None:
        payload = await google_id_token_claims(token)  # looks up the logout list itself
    elif await is_revoked(token):
        return None
    return payload if payload is not None and is_allowed(payload) else None


async def require_token_claims(token: str) -> dict:
    """Claims of a session token or a Google ID token, or HTTP 401. Used by the auth router."""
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


async def revoke(token: str, payload: dict) -> None:
    """Refuse this token for the rest of its life."""
    await revoke_token(token, max(1, int(payload["exp"] - time.time()) + 1))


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
            await revoke(token, payload)


async def _require_request_claims(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict | None:
    """Claims of the caller's session or Google ID token, or HTTP 401. None when auth is off."""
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


def select_owned(model, user_id: str | None) -> Select:
    """The rows of `model` this caller may list: `owns()` as a query, so change them together."""
    q = select(model)
    return q if user_id is None else q.where(model.user_id == user_id)


def auth_deps() -> list:
    """Returns [Depends(_require_request_claims)] when auth is enabled, else []."""
    if AUTH_ENABLED:
        return [Depends(_require_request_claims)]
    return []


async def get_current_user(
    payload: dict | None = Depends(_require_request_claims),
) -> str | None:
    """Returns the Google 'sub' claim (stable user ID), or None in local dev."""
    if payload is None:
        return None
    return payload.get("sub") or None
