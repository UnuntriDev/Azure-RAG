"""With sign-in on, a user reaches only their own rows, and nobody gets in without a session."""

import importlib
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import select

import app as app_package
import app.main  # noqa: F401  # loaded up front, so the fixture can put the originals back
from app.auth import SESSION_COOKIE
from app.db.models import Base, Conversation, Document, Message, QueryLog, Trace

LISTS = {
    Document: "/api/documents",
    Conversation: "/api/chat",
    QueryLog: "/api/query/logs",
    Trace: "/api/traces",
}
SINGLE_ROW = {
    Document: "/api/documents/{}",
    Conversation: "/api/chat/{}",
    Trace: "/api/traces/{}",
}
FIELDS = {
    Document: {"filename": "a.csv", "status": "indexed", "chunk_count": 1},
    Conversation: {"title": "t"},
    QueryLog: {
        "question": "q",
        "answer": "a",
        "sources": [],
        "prompt_version": "v1",
        "latency_ms": 1,
    },
    Trace: {"kind": "rag", "question": "q", "prompt_version": "v1", "spans": [], "total_ms": 1},
}


def _by_name(value):
    return getattr(value, "__name__", None)


def _google(token, _transport, _audience):
    """Stands in for Google: Alice's token is "alice", Bob's is "bob"."""
    if token not in ("alice", "bob"):
        raise ValueError("Invalid token")
    return {"sub": token, "exp": 9999999999}


@pytest.fixture()
async def api(session_factory, monkeypatch):
    """The real app with sign-in on. Routers read AUTH_ENABLED while they are imported, so they
    are imported again here; monkeypatch puts the original modules back."""
    monkeypatch.setattr("app.auth.AUTH_ENABLED", True)
    monkeypatch.setattr("app.auth.id_token.verify_oauth2_token", _google)
    monkeypatch.setattr("app.services.cache._revoked", set())
    monkeypatch.setattr("app.rate_limit.limiter", Limiter(get_remote_address, enabled=False))
    monkeypatch.setattr("app.db.session.SessionLocal", session_factory)
    for attribute in ("main", "routers"):
        monkeypatch.setattr(app_package, attribute, getattr(app_package, attribute))
    for name in [n for n in sys.modules if n == "app.main" or n.startswith("app.routers")]:
        monkeypatch.delitem(sys.modules, name)
    main = importlib.import_module("app.main")

    azure = MagicMock()
    main.app.state.blob_client = azure.blob
    main.app.state.search_client = azure.search
    main.app.state.openai_client = azure.openai
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://test") as http:
        yield SimpleNamespace(
            http=http, app=main.app, azure=azure, chat=main.chat, query=main.query
        )


def _as(user):
    return {"Authorization": f"Bearer {user}"}


async def _insert(db, model, owner):
    row = model(id=uuid.uuid4(), user_id=owner, **FIELDS[model])
    db.add(row)
    if model is Conversation:
        # The same id, so the paths below reach either row.
        db.add(Message(id=row.id, conversation_id=row.id, role="assistant", content="secret"))
    await db.commit()
    return str(row.id)


async def _listed(api, model, user):
    response = await api.http.get(LISTS[model], headers=_as(user))
    assert response.status_code == 200
    return [item["id"] for item in response.json()["items"]]


async def _dump(db):
    return [(await db.execute(select(t))).all() for t in Base.metadata.sorted_tables]


@pytest.mark.parametrize("model", LISTS, ids=_by_name)
async def test_list_shows_only_the_callers_rows(api, db_session, model):
    ids = {owner: await _insert(db_session, model, owner) for owner in ("alice", "bob", None)}
    assert await _listed(api, model, "alice") == [ids["alice"]]
    assert await _listed(api, model, "bob") == [ids["bob"]]


@pytest.mark.parametrize("model", SINGLE_ROW, ids=_by_name)
async def test_owner_can_open_their_row(api, db_session, model):
    row_id = await _insert(db_session, model, "alice")
    response = await api.http.get(SINGLE_ROW[model].format(row_id), headers=_as("alice"))
    assert response.status_code == 200


@pytest.mark.parametrize("owner", ["alice", None], ids=["alices", "ownerless"])
@pytest.mark.parametrize(
    ("method", "path", "model"),
    [
        *(("GET", path, model) for model, path in SINGLE_ROW.items()),
        ("GET", "/api/documents/{}/file", Document),
        ("POST", "/api/documents/{}/analyze", Document),
        ("DELETE", "/api/documents/{}", Document),
        ("DELETE", "/api/chat/{}", Conversation),
        ("PUT", "/api/chat/messages/{}/rating", Conversation),
        ("POST", "/api/chat", Conversation),  # a message into an existing conversation
    ],
    ids=_by_name,
)
async def test_someone_elses_row_is_404_and_untouched(api, db_session, method, path, model, owner):
    row_id = await _insert(db_session, model, owner)
    before = await _dump(db_session)
    response = await api.http.request(
        method,
        path.format(row_id),
        headers=_as("bob"),
        json={"question": "q", "conversation_id": row_id, "agent": False, "rating": "up"},
    )
    assert response.status_code == 404
    assert await _dump(db_session) == before
    assert api.azure.mock_calls == []


@pytest.mark.parametrize("headers", [{}, _as("forged")], ids=["no-credentials", "bad-token"])
async def test_every_endpoint_requires_a_session(api, headers):
    """Walks the schema, so a new endpoint is covered without being listed here."""
    public = ("/api/health", "/api/ready", "/api/auth/")
    statuses = {}
    for path, methods in api.app.openapi()["paths"].items():
        if path.startswith(public):
            continue
        url = path.replace("{", "").replace("}", "")
        for method in methods:
            response = await api.http.request(method, url, headers=headers)
            statuses[f"{method} {path}"] = response.status_code
    assert {*LISTS.values(), "/api/prompts"} <= {key.split()[1] for key in statuses}
    assert {key: code for key, code in statuses.items() if code != 401} == {}


async def test_logged_out_token_is_refused(api):
    api.http.cookies.set(SESSION_COOKIE, "alice")
    assert (await api.http.get("/api/documents")).status_code == 200
    assert (await api.http.post("/api/auth/logout")).status_code == 204
    api.http.cookies.clear()
    assert (await api.http.get("/api/documents", headers=_as("alice"))).status_code == 401
    assert (await api.http.get("/api/documents", headers=_as("bob"))).status_code == 200


@pytest.mark.parametrize("endpoint", ["chat", "query"])
async def test_search_runs_as_the_caller_and_saves_for_them(api, monkeypatch, endpoint):
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(getattr(api, endpoint), "hybrid_search", search)
    response = await api.http.post(
        f"/api/{endpoint}", headers=_as("bob"), json={"question": "q", "agent": False}
    )
    assert response.status_code == 200
    assert search.await_args.kwargs["user_id"] == "bob"

    for model in (QueryLog,) if endpoint == "query" else (Conversation, Trace):
        assert len(await _listed(api, model, "bob")) == 1
        assert await _listed(api, model, "alice") == []


async def test_agent_tools_get_the_callers_id(api, monkeypatch):
    build_tools = MagicMock(side_effect=RuntimeError("stop before the model"))
    monkeypatch.setattr(api.chat, "build_tools", build_tools)
    await api.http.post("/api/chat", headers=_as("bob"), json={"question": "q"})
    assert "bob" in build_tools.call_args.args


async def test_upload_belongs_to_the_caller(api, monkeypatch):
    documents = sys.modules["app.routers.documents"]
    monkeypatch.setattr(documents, "upload_file", AsyncMock(return_value="url"))
    monkeypatch.setattr(documents, "enqueue_ingestion", AsyncMock(return_value=True))
    response = await api.http.post(
        "/api/documents/upload", headers=_as("bob"), files={"file": ("a.csv", b"a,b\n1,2\n")}
    )
    assert response.status_code == 201
    assert await _listed(api, Document, "bob") == [response.json()["id"]]
    assert await _listed(api, Document, "alice") == []
