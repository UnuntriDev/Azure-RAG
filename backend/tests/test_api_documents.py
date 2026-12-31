"""Integration tests: /api/documents endpoints."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.db.models import Conversation, Document, Message, QueryLog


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
