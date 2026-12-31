"""Ingestion and the chunks it leaves in AI Search, against an in-memory index."""

import asyncio
import threading
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from azure.core.exceptions import ResourceNotFoundError
from sqlalchemy import delete

from app.db.models import Document
from app.services.ingestion import indexer
from app.services.ingestion.parsers import ParsedSegment
from app.services.storage.search import delete_document_chunks, fetch_document_chunks


class FakeIndex:
    """At most 1000 hits per search, in no useful order, like the service."""

    def __init__(self, *keys: str):
        self.docs = {k: {"id": k} for k in keys}
        self.upload_sizes: list[int] = []

    async def upload_documents(self, documents, timeout):
        self.upload_sizes.append(len(documents))
        self.docs |= {d["id"]: d for d in documents}
        return [SimpleNamespace(key=d["id"], succeeded=True) for d in documents]

    async def delete_documents(self, documents, timeout):
        assert len(documents) <= 1000
        for d in documents:
            self.docs.pop(d["id"], None)
        return [SimpleNamespace(key=d["id"], succeeded=True) for d in documents]

    async def search(self, filter, top, **_):
        document_id = filter.split("'")[1]
        hits = [d for k, d in reversed(self.docs.items()) if k.startswith(document_id)][:top]

        async def pages():
            for hit in hits:
                yield hit

        return pages()

    async def get_document(self, key, selected_fields, timeout):
        if key not in self.docs:
            raise ResourceNotFoundError
        return self.docs[key]

    async def close(self):
        pass


@pytest.mark.parametrize("chunk_count", [None, 2500])
async def test_every_chunk_of_a_large_document_is_deleted(chunk_count):
    index = FakeIndex(*(f"doc_{i}" for i in range(2500)), "other_0")
    with patch("app.services.storage.search.asyncio.sleep", AsyncMock()):
        await delete_document_chunks(index, "doc", chunk_count)
    assert list(index.docs) == ["other_0"]


async def test_analysis_reads_the_first_chunks_in_order():
    index = FakeIndex(*(f"doc_{i}" for i in range(100)))
    chunks = await fetch_document_chunks(index, "doc", 3)
    assert [c["id"] for c in chunks] == ["doc_0", "doc_1", "doc_2"]
    assert await fetch_document_chunks(index, "gone", 3) == []


@pytest.fixture()
async def ingest(session_factory, indexer_without_azure):
    """Runs ingestion of a 150-chunk document; returns (index, document as saved or None)."""

    async def run(embed, parse=None, status="pending", **options):
        doc_id = uuid.uuid4()
        async with session_factory() as db:
            db.add(Document(id=doc_id, filename="a.pdf", status=status))
            await db.commit()
        index = FakeIndex()
        segments = [ParsedSegment("treść", i, f"s. {i}") for i in range(150)]
        parse = parse or (lambda *_: segments)
        with indexer_without_azure(session_factory, index, parse, embed):
            await indexer.ingest_document(doc_id, **options)
        async with session_factory() as db:
            return index, await db.get(Document, doc_id)

    return run


async def _embed(_client, _deployment, texts):
    return [[0.1]] * len(texts)


async def test_chunks_are_uploaded_in_batches(ingest):
    index, doc = await ingest(_embed)
    assert index.upload_sizes == [64, 64, 22]
    assert (doc.status, doc.chunk_count, len(index.docs)) == ("indexed", 150, 150)


async def test_failure_halfway_leaves_no_searchable_chunks(ingest):
    calls = 0

    async def embed(*args):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("quota")
        return await _embed(*args)

    index, doc = await ingest(embed)
    assert index.upload_sizes == [64, 64]
    assert index.docs == {}
    assert doc.status == "failed"


async def test_document_deleted_during_ingestion_leaves_no_chunks(ingest, db_session):
    async def embed(*args):
        await db_session.execute(delete(Document))
        await db_session.commit()
        return await _embed(*args)

    index, doc = await ingest(embed)
    assert doc is None
    assert index.docs == {}


async def test_indexed_document_is_not_ingested_again(ingest):
    embed = AsyncMock()
    await ingest(embed, status="indexed")
    embed.assert_not_awaited()


async def test_parsing_does_not_block_the_event_loop(ingest):
    loop_ran = threading.Event()

    def parse(*_):
        assert loop_ran.wait(5), "the event loop was blocked"
        return [ParsedSegment("treść", 1, "s. 1")]

    async def other_request():
        await asyncio.sleep(0.05)
        loop_ran.set()

    (_, doc), _ = await asyncio.gather(ingest(_embed, parse), other_request())
    assert doc.status == "indexed"


async def _busy(*_):
    import httpx
    import openai

    raise openai.RateLimitError(
        "host-name.openai.azure.com says slow down",
        response=httpx.Response(429, request=httpx.Request("POST", "https://x")),
        body=None,
    )


async def test_busy_service_reaches_the_worker_for_another_try(ingest):
    with pytest.raises(Exception, match="slow down"):
        await ingest(_busy, retry_transient=True)


async def test_error_shown_to_the_user_names_no_internals(ingest):
    _, doc = await ingest(_busy)
    assert doc.status == "failed" and "chwilowo niedostępna" in doc.error_message

    async def broken(*_):
        raise RuntimeError("host-name.search.windows.net refused")

    _, doc = await ingest(broken)
    assert doc.error_message == "Nie udało się przetworzyć pliku."


async def test_jobs_nobody_will_pick_up_are_marked_failed(session_factory, db_session):
    from datetime import UTC, datetime, timedelta

    long_ago = datetime.now(UTC) - timedelta(hours=1)
    stuck, fresh = uuid.uuid4(), uuid.uuid4()
    db_session.add_all(
        [
            Document(id=stuck, filename="a", status="processing", updated_at=long_ago),
            Document(id=fresh, filename="b", status="pending"),
        ]
    )
    await db_session.commit()
    with patch.object(indexer, "SessionLocal", session_factory):
        await indexer.fail_stale_documents()
    async with session_factory() as db:
        assert (await db.get(Document, stuck)).status == "failed"
        assert (await db.get(Document, fresh)).status == "pending"
