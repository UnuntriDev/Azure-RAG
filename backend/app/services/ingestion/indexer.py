"""Ingestion orchestration: parse → chunk → embed → index."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from itertools import batched

import openai
import structlog
from azure.core.exceptions import HttpResponseError, ServiceRequestError, ServiceResponseError
from sqlalchemy import select, update

from app.config import Settings, get_settings
from app.db.models import Document
from app.db.session import SessionLocal
from app.services.cache import invalidate_search_cache
from app.services.ingestion.chunker import Chunk, chunk_segments
from app.services.ingestion.embedder import embed_texts, make_openai_client
from app.services.ingestion.parsers import DocumentError, parse_document
from app.services.storage.blob import blob_name_for, download_file, make_blob_service_client
from app.services.storage.search import (
    chunk_key,
    delete_document_chunks,
    ensure_index,
    make_index_client,
    make_search_client,
    upload_chunks,
)

logger = structlog.get_logger()

_BATCH = 64  # chunks embedded and uploaded at a time

# A job untouched for this long is treated as dead. One still waiting in a busy queue matches too.
STALE_INGESTION = timedelta(minutes=30)


def stale_documents():
    """Condition for documents whose ingestion started long ago and never finished."""
    return Document.status.in_(("pending", "processing")) & (
        Document.updated_at < datetime.now(UTC) - STALE_INGESTION
    )


async def stale_document_ids() -> list[uuid.UUID]:
    async with SessionLocal() as db:
        return list(await db.scalars(select(Document.id).where(stale_documents())))


async def fail_stale_documents() -> None:
    """Without a queue nothing will pick these up again, so tell the user instead of spinning."""
    async with SessionLocal() as db:
        await db.execute(
            update(Document)
            .where(stale_documents())
            .values(status="failed", error_message="Przetwarzanie przerwano. Wgraj plik ponownie.")
        )
        await db.commit()


def _is_transient(exc: Exception) -> bool:
    """A busy or unreachable Azure service: the same file can succeed a moment later."""
    if isinstance(exc, HttpResponseError):
        return exc.status_code in (408, 429) or (exc.status_code or 0) >= 500
    return isinstance(
        exc,
        openai.APIConnectionError  # timeouts too
        | openai.RateLimitError
        | openai.InternalServerError
        | ServiceRequestError
        | ServiceResponseError,
    )


async def set_status(document_id: uuid.UUID, status: str, **fields: object) -> bool:
    """Returns False when the document no longer exists."""
    async with SessionLocal() as db:
        doc = await db.get(Document, document_id)
        if doc is None:
            return False
        doc.status = status
        for key, value in fields.items():
            setattr(doc, key, value)
        await db.commit()
        return True


async def _remove_chunks(document_id: uuid.UUID, count: int) -> None:
    client = make_search_client(get_settings())
    try:
        await delete_document_chunks(client, str(document_id), count)
    except Exception:
        logger.exception("chunk_cleanup_failed", document_id=str(document_id))
    finally:
        await client.close()


_indexes_ready: set[str] = set()  # indexes this process has already created or found


async def _ensure_index_once(settings: Settings) -> None:
    """Once per process, not per file. An index deleted later needs a restart."""
    name = settings.azure_search_index_name
    if name in _indexes_ready:
        return
    index_client = make_index_client(settings)
    try:
        await ensure_index(index_client, name)
    finally:
        await index_client.close()
    _indexes_ready.add(name)


async def index_chunks(
    settings: Settings, document_id: str, user_id: str | None, filename: str, chunks: list[Chunk]
) -> None:
    """Embed the chunks and put them in the search index under this owner."""
    await _ensure_index_once(settings)

    openai_client = make_openai_client(settings)
    search_client = make_search_client(settings)
    try:
        for batch in batched(chunks, _BATCH):
            embeddings = await embed_texts(
                openai_client,
                settings.azure_openai_embedding_deployment,
                [c.content for c in batch],
            )
            await upload_chunks(
                search_client,
                [
                    {
                        "id": chunk_key(document_id, c.chunk_index),
                        "document_id": document_id,
                        "user_id": user_id,
                        "filename": filename,
                        "page": c.page,
                        "location": c.location,
                        "chunk_index": c.chunk_index,
                        "content": c.content,
                        "embedding": emb,
                    }
                    for c, emb in zip(batch, embeddings, strict=True)
                ],
            )
    finally:
        await openai_client.close()
        await search_client.close()


async def ingest_document(document_id: uuid.UUID, *, retry_transient: bool = False) -> None:
    """With retry_transient a busy Azure service raises, so the caller can run the job again."""
    settings = get_settings()

    async with SessionLocal() as db:
        doc = await db.get(Document, document_id)
        if doc is None:
            logger.warning("ingest_missing_document", document_id=str(document_id))
            return
        if doc.status == "indexed":  # the queue may deliver a finished job again
            return
        filename = doc.filename
        user_id = doc.user_id
        doc.status = "processing"
        await db.commit()

    log = logger.bind(document_id=str(document_id), filename=filename)
    chunks: list[Chunk] = []
    try:
        blob_client = make_blob_service_client(settings)
        try:
            data = await download_file(
                blob_client, settings.azure_storage_container, blob_name_for(document_id, filename)
            )
        finally:
            await blob_client.close()

        # In a thread: without Redis this runs inside the API process.
        chunks = await asyncio.to_thread(lambda: chunk_segments(parse_document(filename, data)))
        if not chunks:
            raise DocumentError("Brak tekstu w dokumencie (skan albo pusty plik?)")

        await index_chunks(settings, str(document_id), user_id, filename, chunks)

        if not await set_status(
            document_id, "indexed", chunk_count=len(chunks), error_message=None
        ):
            log.warning("ingest_document_deleted_meanwhile")
            await _remove_chunks(document_id, len(chunks))
        await invalidate_search_cache(user_id)
        log.info("ingest_done", chunks=len(chunks))
    except Exception as exc:  # top of the job: record the failure, keep the worker alive
        log.exception("ingest_failed")
        if chunks:  # the batches uploaded so far must not show up in answers
            await _remove_chunks(document_id, len(chunks))
            await invalidate_search_cache(user_id)
        if _is_transient(exc):
            if retry_transient:
                raise
            message = "Usługa jest chwilowo niedostępna. Wgraj plik ponownie za kilka minut."
        elif isinstance(exc, DocumentError):
            message = str(exc)
        else:  # the details are in the log; they can name hosts and internals
            message = "Nie udało się przetworzyć pliku."
        await set_status(document_id, "failed", error_message=message[:1000])
