"""Login, logout and /me. Login trades a Google ID token for a session in an HttpOnly cookie."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from app.auth import (
    AUTH_ENABLED,
    SESSION_COOKIE,
    SESSION_SECONDS,
    end_session,
    google_id_token_claims,
    is_allowed,
    issue_session,
    require_token_claims,
    revoke,
)
from app.config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    id_token: str


class UserInfo(BaseModel):
    sub: str
    name: str
    email: str
    picture: str


def _user_info(payload: dict) -> UserInfo:
    return UserInfo(
        sub=payload.get("sub", ""),
        name=payload.get("name") or payload.get("email") or "User",
        email=payload.get("email", ""),
        picture=payload.get("picture", ""),
    )


def _set_session_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        secure=s.cookie_secure,
        samesite=s.cookie_samesite,
        domain=s.cookie_domain or None,
        path="/api",
        max_age=SESSION_SECONDS,
    )


def _clear_session_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(
        key=SESSION_COOKIE,
        httponly=True,
        secure=s.cookie_secure,
        samesite=s.cookie_samesite,
        domain=s.cookie_domain or None,
        path="/api",
    )


@router.post("/login", response_model=UserInfo)
async def login(body: LoginRequest, response: Response) -> UserInfo:
    if not AUTH_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Logowanie jest wyłączone."
        )

    # Only a Google token signs in: a session token must not be able to renew itself.
    payload = await google_id_token_claims(body.id_token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Nie udało się potwierdzić konta."
        )
    if not is_allowed(payload):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="To konto nie ma dostępu do aplikacji."
        )
    # One sign-in per Google token: a copy of it must not open more sessions, also after logout.
    await revoke(body.id_token, payload)
    _set_session_cookie(response, issue_session(payload))
    return _user_info(payload)


@router.post("/logout", status_code=204, dependencies=[Depends(end_session)])
async def logout(response: Response) -> None:
    _clear_session_cookie(response)


@router.get("/me", response_model=UserInfo)
async def me(request: Request) -> UserInfo:
    if not AUTH_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Logowanie jest wyłączone."
        )

    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Zaloguj się, aby kontynuować."
        )

    payload = await require_token_claims(token)
    return _user_info(payload)
