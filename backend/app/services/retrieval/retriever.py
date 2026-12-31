"""Hybrid BM25 + vector search via Azure AI Search, fused with RRF.

When semantic_config is provided the results are re-ranked by Azure AI Search's
semantic ranker (Basic tier or higher, with a semantic configuration on the index).
"""

from azure.search.documents.aio import SearchClient
from azure.search.documents.models import QueryType, VectorizedQuery
from openai import AsyncAzureOpenAI

from app.services.cache import SEARCH_TTL, get_cached, search_key, search_version, set_cached
from app.services.ingestion.embedder import embed_texts
from app.services.storage.search import OP_TIMEOUT

# Both measured with app/eval: with 5 results from 5 neighbours the fragment with the answer was
# missing for 3 questions in 32, with these for none.
TOP_K = 8
# How many vector matches take part in the fusion. A short list drops fragments that both searches
# rank fairly well, which is what the fusion is there to find.
_NEIGHBOURS = 50


def _build_filter(user_id: str | None, document_ids: list[str] | None) -> str | None:
    clauses: list[str] = []
    if user_id is not None:
        owner = user_id.replace("'", "''")  # OData string escaping
        clauses.append(f"user_id eq '{owner}'")
    if document_ids is not None:
        ids = " or ".join(f"document_id eq '{did}'" for did in document_ids)
        clauses.append(f"({ids})")
    return " and ".join(clauses) or None


async def hybrid_search(
    search_client: SearchClient,
    openai_client: AsyncAzureOpenAI,
    embedding_deployment: str,
    question: str,
    *,
    user_id: str | None,
    top_k: int = TOP_K,
    document_ids: list[str] | None = None,
    semantic_config: str | None = None,
) -> list[dict]:
    """Return the best chunks among the caller's own documents.

    user_id has no default on purpose: a caller must decide whose documents are searched.
    None means auth is disabled, so the index has a single tenant.
    """
    if document_ids is not None and not document_ids:
        return []

    key = search_key(
        embedding_deployment,
        question,
        user_id=user_id,
        doc_ids=document_ids,
        top_k=top_k,
        semantic=bool(semantic_config),
        version=await search_version(user_id),
    )
    cached = await get_cached(key)
    if cached is not None:
        return cached

    query_vector = (await embed_texts(openai_client, embedding_deployment, [question]))[0]
    vector_query = VectorizedQuery(
        vector=query_vector, k_nearest_neighbors=_NEIGHBOURS, fields="embedding"
    )

    search_kwargs: dict = dict(
        search_text=question,
        vector_queries=[vector_query],
        filter=_build_filter(user_id, document_ids),
        select=["document_id", "filename", "page", "location", "chunk_index", "content"],
        top=top_k,
    )
    if semantic_config:
        search_kwargs["query_type"] = QueryType.SEMANTIC
        search_kwargs["semantic_configuration_name"] = semantic_config

    # The SDK's default waits minutes, and the chat would hang with it.
    results = await search_client.search(**search_kwargs, timeout=OP_TIMEOUT)

    chunks: list[dict] = []
    async for r in results:
        reranker = r.get("@search.reranker_score")
        score = reranker if reranker is not None else r["@search.score"]
        chunks.append(
            {
                "document_id": r["document_id"],
                "filename": r["filename"],
                "page": r["page"],
                "location": r.get("location") or f"s. {r['page']}",
                "chunk_index": r["chunk_index"],
                "content": r["content"].replace("\x00", ""),  # Postgres rejects NUL
                "score": score,
            }
        )

    if chunks:  # a document shows up in the index a moment after it is marked indexed
        await set_cached(key, chunks, SEARCH_TTL)
    return chunks
