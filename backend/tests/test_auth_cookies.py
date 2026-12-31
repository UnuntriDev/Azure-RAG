"""Tests for HttpOnly cookie auth flow (login / logout / me + cookie-based request auth)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth import SESSION_COOKIE

FAKE_PAYLOAD = {
    "sub": "google-uid-123",
    "name": "Test User",
    "email": "test@example.com",
    "picture": "https://example.com/photo.jpg",
    "aud": "fake-client-id",
    "iss": "accounts.google.com",
    "exp": 9999999999,
}


@pytest.fixture()
async def auth_client(expiring_session_factory):
    """Client with auth ENABLED and Google verification mocked."""
    with (
        patch("app.auth.AUTH_ENABLED", True),
        patch("app.auth._s", MagicMock(google_client_id="fake-client-id")),
        patch("app.services.cache._revoked", set()),  # sign-ins must not leak between tests
        patch("app.routers.auth_routes.AUTH_ENABLED", True),
        patch("app.rate_limit.limiter", MagicMock(limit=lambda *a, **kw: lambda fn: fn)),
    ):
        from app.db.session import get_db
        from app.dependencies import get_blob_service, get_search_client
        from app.main import create_app

        app = create_app()

        async def override_db():
            async with expiring_session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_blob_service] = lambda: MagicMock()
        app.dependency_overrides[get_search_client] = lambda: AsyncMock()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac

        app.dependency_overrides.clear()


def _mock_verify(token, transport, audience):
    if token == "valid-google-token":
        return FAKE_PAYLOAD
    raise ValueError("Invalid token")


class TestLoginEndpoint:
    async def test_login_sets_cookie_and_returns_user(self, auth_client: AsyncClient):
        with patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify):
            resp = await auth_client.post(
                "/api/auth/login",
                json={"id_token": "valid-google-token"},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["sub"] == "google-uid-123"
        assert body["name"] == "Test User"
        assert body["email"] == "test@example.com"

        # Our own token: Google's would end the session after an hour.
        assert resp.cookies[SESSION_COOKIE] != "valid-google-token"
        assert (await auth_client.get("/api/auth/me")).json()["email"] == "test@example.com"

    async def test_login_rejects_invalid_token(self, auth_client: AsyncClient):
        with patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify):
            resp = await auth_client.post(
                "/api/auth/login",
                json={"id_token": "bad-token"},
            )
        assert resp.status_code == 401


class TestLogoutEndpoint:
    async def test_logout_clears_cookie(self, auth_client: AsyncClient):
        resp = await auth_client.post("/api/auth/logout")
        assert resp.status_code == 204
        set_cookie = resp.headers.get("set-cookie", "")
        assert SESSION_COOKIE in set_cookie

    @pytest.mark.parametrize("sent_as", ["cookie", "bearer"])
    async def test_copied_token_stops_working_after_logout(self, auth_client: AsyncClient, sent_as):
        bearer = {"Authorization": "Bearer valid-google-token"}
        with (
            patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify),
            patch("app.services.cache._revoked", set()),
        ):
            assert (await auth_client.get("/api/documents", headers=bearer)).status_code == 200

            if sent_as == "cookie":
                login = await auth_client.post(
                    "/api/auth/login", json={"id_token": "valid-google-token"}
                )
                bearer = {"Authorization": f"Bearer {login.cookies[SESSION_COOKIE]}"}
                await auth_client.post("/api/auth/logout")
                auth_client.cookies.clear()
            else:
                await auth_client.post("/api/auth/logout", headers=bearer)

            assert (await auth_client.get("/api/documents", headers=bearer)).status_code == 401
            login = await auth_client.post(
                "/api/auth/login", json={"id_token": "valid-google-token"}
            )
            assert login.status_code == 401  # nor can the Google token open a new session


class TestMeEndpoint:
    async def test_me_returns_user_with_valid_cookie(self, auth_client: AsyncClient):
        with patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify):
            await auth_client.post("/api/auth/login", json={"id_token": "valid-google-token"})
        resp = await auth_client.get("/api/auth/me")
        assert resp.status_code == 200
        assert resp.json()["sub"] == "google-uid-123"

    async def test_me_returns_401_without_cookie(self, auth_client: AsyncClient):
        resp = await auth_client.get("/api/auth/me")
        assert resp.status_code == 401


class TestCookieAuth:
    async def test_request_with_cookie_is_authorized(self, auth_client: AsyncClient):
        with patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify):
            await auth_client.post("/api/auth/login", json={"id_token": "valid-google-token"})
        resp = await auth_client.get("/api/documents")  # Google is no longer asked
        assert resp.status_code == 200

    async def test_request_without_credentials_returns_401(self, auth_client: AsyncClient):
        resp = await auth_client.get("/api/documents")
        assert resp.status_code == 401

    async def test_bearer_fallback_still_works(self, auth_client: AsyncClient):
        with patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify):
            resp = await auth_client.get(
                "/api/documents",
                headers={"Authorization": "Bearer valid-google-token"},
            )
        assert resp.status_code == 200


class TestSession:
    async def _login(self, client: AsyncClient) -> str:
        with patch("app.auth.id_token.verify_oauth2_token", side_effect=_mock_verify):
            resp = await client.post("/api/auth/login", json={"id_token": "valid-google-token"})
        return resp.cookies[SESSION_COOKIE]

    async def test_altered_session_is_refused(self, auth_client: AsyncClient):
        import base64
        import json

        body, _, signature = (await self._login(auth_client)).rpartition(".")
        claims = json.loads(base64.urlsafe_b64decode(body))
        forged = base64.urlsafe_b64encode(json.dumps({**claims, "sub": "someone-else"}).encode())
        auth_client.cookies.set(SESSION_COOKIE, f"{forged.decode()}.{signature}")
        assert (await auth_client.get("/api/documents")).status_code == 401

    async def test_session_ends_after_its_lifetime(self, auth_client: AsyncClient):
        from app.auth import SESSION_SECONDS, time

        await self._login(auth_client)
        later = time.time() + SESSION_SECONDS + 1
        with patch("app.auth.time.time", return_value=later):
            assert (await auth_client.get("/api/documents")).status_code == 401

    async def test_session_cannot_renew_itself(self, auth_client: AsyncClient):
        session = await self._login(auth_client)
        resp = await auth_client.post("/api/auth/login", json={"id_token": session})
        assert resp.status_code == 401

    async def test_only_listed_accounts_get_in(self, auth_client: AsyncClient):
        verified = {**FAKE_PAYLOAD, "email_verified": True}
        with patch("app.auth.id_token.verify_oauth2_token", return_value=verified):
            with patch("app.auth._ALLOWED", frozenset({"@other.com"})):
                denied = await auth_client.post("/api/auth/login", json={"id_token": "t"})
            with patch("app.auth._ALLOWED", frozenset({"@example.com"})):
                allowed = await auth_client.post("/api/auth/login", json={"id_token": "t"})
            with (
                patch("app.auth._ALLOWED", frozenset({"@example.com"})),
                patch("app.auth.id_token.verify_oauth2_token", return_value=FAKE_PAYLOAD),
            ):
                unverified = await auth_client.post("/api/auth/login", json={"id_token": "u"})
        assert (denied.status_code, unverified.status_code, allowed.status_code) == (403, 403, 200)
        # Taken off the list: the session they already hold stops working at once.
        with patch("app.auth._ALLOWED", frozenset({"boss@example.com"})):
            assert (await auth_client.get("/api/documents")).status_code == 401

    async def test_session_from_before_the_list_needs_a_verified_address(self, auth_client):
        await self._login(auth_client)  # no list yet, and Google has not verified this address
        with patch("app.auth._ALLOWED", frozenset({"@example.com"})):
            assert (await auth_client.get("/api/documents")).status_code == 401
