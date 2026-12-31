"""Sign-in through Google's real verification code. Only the certificate download is replaced, so
the signature, the audience, the issuer and the expiry are checked as in production."""

import datetime
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import crypt, jwt

from app.auth import google_id_token_claims

CLIENT_ID = "our-app.apps.googleusercontent.com"


def _key_and_cert() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    return private.decode(), cert.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture(scope="module")
def google():
    return _key_and_cert()


@pytest.fixture(scope="module")
def stranger():
    return _key_and_cert()


def _token(key: str, **changes) -> str:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "user-1",
        "email": "ola@example.com",
        "iat": now - 60,
        "exp": now + 3600,
    }
    signer = crypt.RSASigner.from_string(key, key_id="k1")
    return jwt.encode(signer, claims | changes).decode()


async def _claims(token: str, cert: str) -> dict | None:
    certs = SimpleNamespace(status=200, data=json.dumps({"k1": cert}).encode())
    with (
        patch("app.auth._s", MagicMock(google_client_id=CLIENT_ID)),
        patch("app.auth._transport", lambda *args, **kwargs: certs),
    ):
        return await google_id_token_claims(token)


async def test_a_token_google_signed_for_this_app_is_accepted(google):
    key, cert = google
    claims = await _claims(_token(key), cert)
    assert claims is not None and claims["sub"] == "user-1"


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "another-app.apps.googleusercontent.com"},
        {"iss": "https://evil.example.com"},
        {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
    ],
    ids=["issued for another app", "another issuer", "expired"],
)
async def test_a_signed_token_that_is_not_for_us_is_refused(google, changes):
    key, cert = google
    assert await _claims(_token(key, **changes), cert) is None


async def test_a_token_signed_by_someone_else_is_refused(google, stranger):
    assert await _claims(_token(stranger[0]), google[1]) is None
