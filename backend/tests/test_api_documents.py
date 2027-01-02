"""Integration tests: /api/documents endpoints."""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

import pytest
from azure.core.exceptions import ResourceNotFoundError, ServiceRequestError
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db.models import Conversation, Document, Message, QueryLog
from app.db.session import get_db


async def _insert_doc(
    db: AsyncSession,
    *,
    filename: str = "test.pdf",
    status: str = "indexed",
    user_id: str | None = None,
    chunk_count: int | None = 5,
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        filename=filename,
        status=status,
        user_id=user_id,
        chunk_count=chunk_count,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)
    return doc


async def test_list_documents_empty(client: AsyncClient):
    resp = await client.get("/api/documents")
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["next_cursor"] is None


async def test_list_documents_with_data(client: AsyncClient, db_session: AsyncSession):
    await _insert_doc(db_session, filename="a.pdf")
    await _insert_doc(db_session, filename="b.pdf")
    resp = await client.get("/api/documents")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    filenames = {d["filename"] for d in items}
    assert filenames == {"a.pdf", "b.pdf"}


async def test_get_document(client: AsyncClient, db_session: AsyncSession):
    doc = await _insert_doc(db_session)
    resp = await client.get(f"/api/documents/{doc.id}")
    assert resp.status_code == 200
    assert resp.json()["filename"] == "test.pdf"


async def test_get_document_not_found(client: AsyncClient):
    fake_id = uuid.uuid4()
    resp = await client.get(f"/api/documents/{fake_id}")
    assert resp.status_code == 404


async def test_delete_document_indexed(client: AsyncClient, db_session: AsyncSession):
    doc = await _insert_doc(db_session, status="indexed")
    resp = await client.delete(f"/api/documents/{doc.id}")
    assert resp.status_code == 204

    resp2 = await client.get(f"/api/documents/{doc.id}")
    assert resp2.status_code == 404


async def test_delete_document_processing_blocked(client: AsyncClient, db_session: AsyncSession):
    doc = await _insert_doc(db_session, status="processing")
    resp = await client.delete(f"/api/documents/{doc.id}")
    assert resp.status_code == 409


async def test_delete_document_pending_blocked(client: AsyncClient, db_session: AsyncSession):
    doc = await _insert_doc(db_session, status="pending")
    resp = await client.delete(f"/api/documents/{doc.id}")
    assert resp.status_code == 409


async def test_delete_document_not_found(client: AsyncClient):
    resp = await client.delete(f"/api/documents/{uuid.uuid4()}")
    assert resp.status_code == 404


@pytest.mark.parametrize(("age_minutes", "expected"), [(5, 409), (60, 204)])
async def test_only_an_abandoned_ingestion_can_be_deleted(
    client: AsyncClient, db_session: AsyncSession, age_minutes: int, expected: int
):
    doc = await _insert_doc(db_session, status="processing", chunk_count=None)
    doc.updated_at = datetime.now(UTC) - timedelta(minutes=age_minutes)
    await db_session.commit()
    with patch("app.routers.documents.delete_document_chunks", AsyncMock(return_value=0)):
        resp = await client.delete(f"/api/documents/{doc.id}")
    assert resp.status_code == expected


async def test_delete_erases_the_text_saved_with_answers(
    client: AsyncClient, db_session: AsyncSession
):
    doc = await _insert_doc(db_session, user_id="alice")
    other = await _insert_doc(db_session, user_id="alice")
    sources = [
        {"document_id": str(d.id), "filename": d.filename, "location": "s. 1", "content": "tajne"}
        for d in (doc, other)
    ]
    conv = Conversation(id=uuid.uuid4(), user_id="alice")
    db_session.add(conv)
    await db_session.flush()
    db_session.add_all(
        [
            Message(conversation_id=conv.id, role="user", content="q"),
            Message(conversation_id=conv.id, role="assistant", content="a", sources=sources),
            QueryLog(
                user_id="alice",
                question="q",
                answer="a",
                sources=sources,
                prompt_version="v1",
                latency_ms=1,
            ),
        ]
    )
    await db_session.commit()

    client._transport.app.dependency_overrides[get_current_user] = lambda: "alice"
    assert (await client.delete(f"/api/documents/{doc.id}")).status_code == 204

    logs = (await client.get("/api/query/logs")).json()["items"]
    messages = (await client.get(f"/api/chat/{conv.id}")).json()["messages"]
    saved = [logs[0]["sources"], next(m["sources"] for m in messages if m["sources"])]
    for erased, kept in saved:
        assert (erased["content"], erased["filename"], erased["location"]) == (
            "",
            "test.pdf",
            "s. 1",
        )
        assert kept["content"] == "tajne"


async def test_answer_finished_after_a_delete_does_not_keep_the_text(db_session: AsyncSession):
    """A document deleted while an answer streams must not come back through its sources."""
    from app.services.sources import blank_deleted_sources

    kept = await _insert_doc(db_session)
    gone = str(uuid.uuid4())
    sources = [
        {"document_id": str(kept.id), "content": "stays"},
        {"document_id": gone, "content": "secret"},
    ]

    assert [s["content"] for s in await blank_deleted_sources(db_session, sources)] == ["stays", ""]


async def test_upload_stores_the_whole_file(client: AsyncClient):
    """Only the first bytes are read for the format check; storage must still get all of them."""
    stored = []

    async def keep(_client, _container, _name, stream, length):
        stored.append((stream.read(), length))

    body = b"%PDF-1.7 " + b"x" * 2_000_000  # large enough to be kept on disk, not in memory
    with (
        patch("app.routers.documents.upload_file", keep),
        patch("app.routers.documents.enqueue_ingestion", AsyncMock(return_value=True)),
    ):
        resp = await client.post("/api/documents/upload", files={"file": ("a.pdf", body)})
    assert resp.status_code == 201
    assert stored == [(body, len(body))]


async def test_upload_leaves_no_file_behind_when_the_database_fails(client: AsyncClient):
    with (
        patch("app.routers.documents.upload_file", AsyncMock()),
        patch("app.routers.documents.delete_file", AsyncMock()) as delete,
        patch.object(AsyncSession, "commit", AsyncMock(side_effect=RuntimeError("db down"))),
        pytest.raises(RuntimeError),
    ):
        await client.post("/api/documents/upload", files={"file": ("a.csv", b"a,b\n1,2\n")})
    assert delete.await_args.args[2].endswith(".csv")


@pytest.mark.parametrize(
    ("owner", "status"), [("alice", "indexed"), ("alice", "failed"), ("bob", "indexed")]
)
async def test_upload_names_only_the_callers_own_copy(
    client: AsyncClient, db_session: AsyncSession, owner: str, status: str
):
    body = b"a,b\n1,2\n"
    doc = await _insert_doc(db_session, filename="old.csv", status=status, user_id=owner)
    doc.content_hash = hashlib.sha256(body).hexdigest()
    doc.created_at = datetime(2020, 1, 1, tzinfo=UTC)
    await db_session.commit()
    client._transport.app.dependency_overrides[get_current_user] = lambda: "alice"

    async def duplicate_of(filename: str) -> str | None:
        resp = await client.post("/api/documents/upload", files={"file": (filename, body)})
        assert resp.status_code == 201
        return resp.json()["duplicate_of"]

    with (
        patch("app.routers.documents.upload_file", AsyncMock()),
        patch("app.routers.documents.enqueue_ingestion", AsyncMock(return_value=True)),
    ):
        expected = "old.csv" if (owner, status) == ("alice", "indexed") else None
        assert await duplicate_of("new.csv") == expected
        assert await duplicate_of("newer.csv") == "new.csv"  # the newest copy


def _blob_download(client: AsyncClient) -> AsyncMock:
    return client._transport.app.state.blob_client.get_blob_client.return_value.download_blob


@pytest.mark.parametrize(
    ("filename", "media_type", "disposition"),
    [
        ('Umowa "ąę"\r\nX-Evil: 1;.PDF', "application/pdf", "inline"),
        ("<b>'日本'\r\nX-Evil: 1.pdf.csv", "application/octet-stream", "attachment"),
    ],
    ids=["pdf", "other"],
)
async def test_only_a_pdf_opens_in_the_browser(
    client: AsyncClient, session_factory, filename, media_type, disposition
):
    async def chunks():
        assert not db.in_transaction()  # a slow download must not hold a database connection
        yield b"<script>"
        yield b"</script>"

    _blob_download(client).return_value = SimpleNamespace(size=17, chunks=chunks)
    async with session_factory() as db:
        client._transport.app.dependency_overrides[get_db] = lambda: db
        doc = await _insert_doc(db, filename=filename)
        resp = await client.get(f"/api/documents/{doc.id}/file")

    assert resp.status_code == 200
    assert resp.content == b"<script></script>"
    assert resp.headers["Content-Type"] == media_type
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Cache-Control"] == "private, no-store"
    kind, name = resp.headers["Content-Disposition"].split("; filename*=utf-8''")
    assert (kind, unquote(name)) == (disposition, filename)
    assert name.isascii() and not set(name) & set("\r\n\"';")


async def test_original_that_cannot_be_opened(
    client: AsyncClient, db_session: AsyncSession, monkeypatch
):
    doc = await _insert_doc(db_session)

    async def status(download) -> int:
        _blob_download(client).side_effect = download
        return (await client.get(f"/api/documents/{doc.id}/file")).status_code

    async def never_answers(**_):
        await asyncio.Event().wait()

    assert await status(ResourceNotFoundError("gone")) == 404
    assert await status(ServiceRequestError("busy")) == 502
    monkeypatch.setattr("app.routers.documents._OPEN_TIMEOUT", 0.01)
    assert await status(never_answers) == 502
