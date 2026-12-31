"""Tests for auth helpers."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from google.auth.exceptions import TransportError

from app.auth import _CachedCertsRequest, owns


def _row(user_id: str | None):
    return SimpleNamespace(user_id=user_id)


def test_owner_sees_their_row():
    assert owns(_row("user1"), "user1")


def test_other_user_is_refused():
    assert not owns(_row("user1"), "user2")


def test_row_without_owner_is_hidden_from_signed_in_users():
    assert not owns(_row(None), "user1")


def test_everything_is_visible_with_auth_off():
    assert owns(_row("user1"), None)
    assert owns(_row(None), None)


def test_google_certs_are_fetched_once_and_survive_an_outage():
    certs = SimpleNamespace(status=200, data=b"{}")
    with (
        patch("app.auth.google_requests.Request.__call__", return_value=certs) as fetch,
        patch("app.auth.time.monotonic", return_value=1000.0) as now,
    ):
        request = _CachedCertsRequest()
        assert request("url") is certs
        assert request("url") is certs
        assert fetch.call_count == 1

        now.return_value += 3601
        fetch.side_effect = TransportError("Google is down")
        assert request("url") is certs
        assert request("url") is certs
        assert fetch.call_count == 2  # and an outage is not retried on every request


def test_google_error_page_is_not_cached():
    error = SimpleNamespace(status=503, data=b"")
    with patch("app.auth.google_requests.Request.__call__", return_value=error) as fetch:
        request = _CachedCertsRequest()
        for _ in range(2):
            with pytest.raises(TransportError):
                request("url")
        assert fetch.call_count == 2
