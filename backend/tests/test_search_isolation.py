"""A user must only ever search their own documents, whichever endpoint runs the search."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest
from azure.search.documents.indexes.models import SemanticSearch
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import get_current_user
from app.db.models import Document
from app.services.agent.tools import build_tools
from app.services.ingestion import indexer
from app.services.ingestion.parsers import ParsedSegment
from app.services.retrieval.retriever import hybrid_search
from app.services.storage.search import build_index, ensure_index

HIT = {
    "document_id": "d1",
    "filename": "a.pdf",
    "page": 1,
    "location": "s. 1",
    "chunk_index": 0,
    "content": "tekst",
    "@search.score": 1.0,
}


class FakeSearch:
    """Records the filter of every search and returns the given hits."""

    def __init__(self, *hits: dict, during_search=None):
        self.filters: list[str | None] = []
        self.hits = hits
        self.during_search = during_search

    async def search(self, **kwargs):
        self.filters.append(kwargs["filter"])
        if self.during_search:
            await self.during_search()

        async def pages():
            for hit in self.hits:
                yield hit

        return pages()


@pytest.fixture(autouse=True)
def _embeddings():
    with patch("app.services.retrieval.retriever.embed_texts", AsyncMock(return_value=[[0.1]])):
        yield


async def test_filter_combines_owner_and_requested_documents():
    search = FakeSearch()
    await hybrid_search(search, None, "emb", "q", user_id="alice", document_ids=["d1", "d2"])
    assert search.filters == ["user_id eq 'alice' and (document_id eq 'd1' or document_id eq 'd2')"]


async def test_quote_in_user_id_cannot_escape_the_filter():
    search = FakeSearch()
    await hybrid_search(search, None, "emb", "q", user_id="x' or 'a' eq 'a")
    assert search.filters == ["user_id eq 'x'' or ''a'' eq ''a'"]


async def test_empty_document_list_searches_nothing():
    search = FakeSearch()
    assert await hybrid_search(search, None, "emb", "q", user_id="alice", document_ids=[]) == []
    assert search.filters == []


async def test_cached_results_are_not_shared_between_users():
    search = FakeSearch(HIT)
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    with patch("app.services.cache._client", redis):
        await hybrid_search(search, None, "emb", "q", user_id="alice")
        await hybrid_search(search, None, "emb", "q", user_id="alice")  # served from cache
        await hybrid_search(search, None, "emb", "q", user_id="bob")
    assert search.filters == ["user_id eq 'alice'", "user_id eq 'bob'"]


async def test_empty_result_is_not_cached():
    """A new document reaches the index a moment after it is marked indexed."""
    search = FakeSearch()
    with patch("app.services.cache._client", fakeredis.FakeAsyncRedis(decode_responses=True)):
        await hybrid_search(search, None, "emb", "q", user_id="alice")
        await hybrid_search(search, None, "emb", "q", user_id="alice")
    assert len(search.filters) == 2


async def test_search_that_ran_during_a_delete_is_not_served_afterwards():
    from app.services.cache import invalidate_search_cache

    async def delete_document():
        await invalidate_search_cache("alice")

    search = FakeSearch(HIT, during_search=delete_document)
    with patch("app.services.cache._client", fakeredis.FakeAsyncRedis(decode_responses=True)):
        await hybrid_search(search, None, "emb", "q", user_id="alice")
        search.during_search = None
        await hybrid_search(search, None, "emb", "q", user_id="alice")
    assert len(search.filters) == 2


@pytest.mark.parametrize("path", ["/api/query", "/api/chat"])
async def test_endpoints_search_as_the_signed_in_user(client, path):
    from app.dependencies import get_search_client

    app = client._transport.app
    search = FakeSearch()
    app.dependency_overrides[get_search_client] = lambda: search
    app.dependency_overrides[get_current_user] = lambda: "alice"

    foreign_id = str(uuid.uuid4())
    resp = await client.post(
        path, json={"question": "q", "agent": False, "document_ids": [foreign_id]}
    )

    assert resp.status_code == 200
    assert len(search.filters) == 1
    assert search.filters[0].startswith("user_id eq 'alice'")


async def test_agent_tools_search_as_the_signed_in_user():
    search = FakeSearch()
    settings = MagicMock(azure_openai_embedding_deployment="emb", azure_search_semantic_config="")
    tools = {t.name: t for t in build_tools(search, None, settings, [], "alice")}

    await tools["search_documents"].ainvoke({"query": "a"})
    await tools["compare_documents"].ainvoke({"query_a": "b", "query_b": "c"})

    assert search.filters == ["user_id eq 'alice'"] * 3


async def test_ingestion_stores_the_owner_with_every_chunk(_engine, db_session):
    doc = Document(
        id=uuid.uuid4(), filename="a.pdf", blob_url="x", status="pending", user_id="alice"
    )
    db_session.add(doc)
    await db_session.commit()

    upload = AsyncMock()
    with (
        patch.object(indexer, "SessionLocal", async_sessionmaker(_engine, class_=AsyncSession)),
        patch.object(indexer, "make_blob_service_client", return_value=AsyncMock()),
        patch.object(indexer, "make_openai_client", return_value=AsyncMock()),
        patch.object(indexer, "make_index_client", return_value=AsyncMock()),
        patch.object(indexer, "make_search_client", return_value=AsyncMock()),
        patch.object(indexer, "ensure_index", AsyncMock()),
        patch.object(indexer, "download_file", AsyncMock(return_value=b"")),
        patch.object(indexer, "parse_document", return_value=[ParsedSegment("treść", 1, "s. 1")]),
        patch.object(indexer, "embed_texts", AsyncMock(return_value=[[0.1]])),
        patch.object(indexer, "upload_chunks", upload),
    ):
        await indexer.ingest_document(doc.id)

    chunks = upload.await_args.args[1]
    assert [c["user_id"] for c in chunks] == ["alice"]
    await db_session.refresh(doc)
    assert doc.status == "indexed"


async def test_existing_index_keeps_its_analyzer():
    """Azure AI Search refuses to change it, so trying would break every startup and ingest."""
    old = build_index("docs")
    content = next(f for f in old.fields if f.name == "content")
    assert content.analyzer_name == "pl.microsoft"
    content.analyzer_name = None
    index_client = SimpleNamespace(
        get_index=AsyncMock(return_value=old), create_or_update_index=AsyncMock()
    )
    await ensure_index(index_client, "docs")
    index_client.create_or_update_index.assert_not_awaited()


async def test_existing_index_gains_the_owner_field_and_keeps_its_settings():
    old = build_index("docs")
    old.fields = [f for f in old.fields if f.name != "user_id"]
    old.semantic_search = SemanticSearch(configurations=[])
    index_client = SimpleNamespace(
        get_index=AsyncMock(return_value=old), create_or_update_index=AsyncMock()
    )

    await ensure_index(index_client, "docs")
    await ensure_index(index_client, "docs")  # already migrated

    index_client.create_or_update_index.assert_awaited_once()
    updated = index_client.create_or_update_index.await_args.args[0]
    assert "user_id" in [f.name for f in updated.fields]
    assert updated.semantic_search is not None
