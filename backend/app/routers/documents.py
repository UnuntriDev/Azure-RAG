import asyncio
import hashlib
import logging
import uuid
from itertools import batched
from urllib.parse import quote

from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.search.documents.aio import SearchClient
from azure.storage.blob.aio import BlobServiceClient
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from openai import AsyncAzureOpenAI
from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.auth import auth_deps, get_current_user, owns, select_owned
from app.config import Settings, get_settings
from app.db.models import Conversation, Document, Message, QueryLog
from app.db.session import get_db
from app.dependencies import get_blob_service, get_openai_client, get_search_client
from app.middleware import DOCUMENTS_PREFIX, UPLOAD_ROUTE, upload_too_large
from app.pagination import paginate
from app.rate_limit import ANALYZE_LIMIT, FILE_LIMIT, UPLOAD_LIMIT, limiter
from app.schemas.analysis import DocumentAnalysis
from app.schemas.documents import DocumentRead, DocumentUploadResponse
from app.schemas.pagination import CursorPage
from app.services.cache import invalidate_search_cache
from app.services.generation.analyzer import analyze_document
from app.services.ingestion.indexer import ingest_document, stale_documents
from app.services.ingestion.parsers import validate_upload
from app.services.storage.blob import blob_name_for, delete_file, open_file, upload_file
from app.services.storage.search import delete_document_chunks, fetch_document_chunks
from app.worker import enqueue_ingestion

router = APIRouter(prefix=DOCUMENTS_PREFIX, tags=["documents"], dependencies=auth_deps())

# Keeps the prompt within the model's window: a long document is analysed by its beginning.
MAX_ANALYZED_CHUNKS = 30


@router.post(UPLOAD_ROUTE, response_model=DocumentUploadResponse, status_code=201)
@limiter.limit(UPLOAD_LIMIT)
async def upload_document(
    request: Request,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    blob: BlobServiceClient = Depends(get_blob_service),
    settings: Settings = Depends(get_settings),
    user_id: str | None = Depends(get_current_user),
) -> DocumentUploadResponse:
    filename = file.filename or ""

    max_bytes = settings.max_upload_mb * 1024 * 1024
    too_large = upload_too_large(settings.max_upload_mb)
    size = file.size or 0  # counted by the server while it received the file
    if size > max_bytes:
        raise HTTPException(status_code=413, detail=too_large)
    if not size:
        raise HTTPException(status_code=400, detail="Plik jest pusty.")
    # The file stays on disk: only its first bytes are read here, and storage gets it in blocks.
    error = validate_upload(filename, await file.read(8))
    if error:
        raise HTTPException(status_code=400, detail=error)
    await file.seek(0)
    digest = await run_in_threadpool(hashlib.file_digest, file.file, "sha256")
    content_hash = digest.hexdigest()
    await file.seek(0)

    # id up-front so blob name and DB row share the same uuid
    doc_id = uuid.uuid4()
    container, blob_name = settings.azure_storage_container, blob_name_for(doc_id, filename)
    await upload_file(blob, container, blob_name, file.file, size)

    try:
        duplicate_of = await db.scalar(
            select_owned(Document, user_id)
            .with_only_columns(Document.filename)
            .where(Document.content_hash == content_hash, Document.status != "failed")
            .order_by(Document.created_at.desc())
            .limit(1)
        )
        db.add(
            Document(
                id=doc_id,
                filename=filename,
                status="pending",
                user_id=user_id,
                content_hash=content_hash,
            )
        )
        await db.commit()
    except Exception:
        # Without its row the file would belong to no one and nobody could delete it.
        await delete_file(blob, container, blob_name)
        raise

    enqueued = await enqueue_ingestion(doc_id)
    if not enqueued:
        background.add_task(ingest_document, doc_id)
    return DocumentUploadResponse(
        id=doc_id, filename=filename, status="pending", duplicate_of=duplicate_of
    )


@router.get("", response_model=CursorPage[DocumentRead])
async def list_documents(
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user_id: str | None = Depends(get_current_user),
) -> dict:
    q = select_owned(Document, user_id)
    return await paginate(
        db, q, cursor=cursor, sort_column=Document.created_at, id_column=Document.id, limit=limit
    )


@router.get("/{document_id}", response_model=DocumentRead)
async def get_document(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: str | None = Depends(get_current_user),
) -> Document:
    doc = await db.get(Document, document_id)
    if doc is None or not owns(doc, user_id):
        raise HTTPException(status_code=404, detail="Dokument nie istnieje.")
    return doc


# Seconds. The SDK retries a busy Azure for over a minute, in front of a blank tab.
_OPEN_TIMEOUT = 15


@router.get("/{document_id}/file", response_class=StreamingResponse)
@limiter.limit(FILE_LIMIT)
async def open_original(
    request: Request,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    blob: BlobServiceClient = Depends(get_blob_service),
    settings: Settings = Depends(get_settings),
    user_id: str | None = Depends(get_current_user),
) -> StreamingResponse:
    """The uploaded file itself: a PDF opens in the browser, anything else is downloaded."""
    doc = await db.get(Document, document_id)
    if doc is None or not owns(doc, user_id):
        raise HTTPException(status_code=404, detail="Dokument nie istnieje.")
    filename = doc.filename
    await db.commit()  # ends the read: get_db stays open until the whole file is sent

    blob_name = blob_name_for(document_id, filename)
    try:
        async with asyncio.timeout(_OPEN_TIMEOUT):
            stream = await open_file(blob, settings.azure_storage_container, blob_name)
    except ResourceNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="Oryginalny plik nie jest już dostępny."
        ) from exc
    except (AzureError, TimeoutError) as exc:
        raise HTTPException(
            status_code=502, detail="Nie udało się otworzyć pliku. Spróbuj ponownie."
        ) from exc

    # Only a PDF may open on this origin: an uploaded page shown as HTML would run as our own.
    if blob_name.endswith(".pdf"):
        media_type, disposition = "application/pdf", "inline"
    else:
        media_type, disposition = "application/octet-stream", "attachment"
    return StreamingResponse(
        stream.chunks(),
        media_type=media_type,
        headers={
            "Content-Disposition": f"{disposition}; filename*=utf-8''{quote(filename, safe='')}",
            "Content-Length": str(stream.size),
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{document_id}/analyze", response_model=DocumentAnalysis)
@limiter.limit(ANALYZE_LIMIT)
async def analyze(
    request: Request,
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    search: SearchClient = Depends(get_search_client),
    openai_client: AsyncAzureOpenAI = Depends(get_openai_client),
    settings: Settings = Depends(get_settings),
    user_id: str | None = Depends(get_current_user),
) -> DocumentAnalysis:
    """Structured-output analysis of one document (summary, key points, entities, questions)."""
    doc = await db.get(Document, document_id)
    if doc is None or not owns(doc, user_id):
        raise HTTPException(status_code=404, detail="Dokument nie istnieje.")
    if doc.status != "indexed":
        raise HTTPException(status_code=409, detail="Dokument nie jest jeszcze zaindeksowany.")

    filename, chunk_count = doc.filename, doc.chunk_count or 0
    await db.commit()  # ends the read, so the slow Azure calls below hold no DB connection

    chunks = await fetch_document_chunks(
        search, str(document_id), min(chunk_count, MAX_ANALYZED_CHUNKS)
    )
    if not chunks:
        raise HTTPException(status_code=404, detail="Brak treści dokumentu w indeksie.")

    return await analyze_document(
        openai_client,
        settings.azure_openai_chat_deployment,
        filename,
        [c["content"] for c in chunks],
    )


async def _erase_saved_fragments(db: AsyncSession, doc: Document) -> None:
    """Blank the document's text in saved sources; the file name and location stay as the label."""
    document_id = str(doc.id)
    queries = (
        (QueryLog, select(QueryLog.id), QueryLog.user_id),
        (Message, select(Message.id).join(Message.conversation), Conversation.user_id),
    )
    for model, ids, owner in queries:
        # Rows without an owner were saved while sign-in was off, which searches everything.
        found = await db.scalars(
            ids.where(
                or_(owner == doc.user_id, owner.is_(None)),
                cast(model.sources, Text).contains(document_id),
            )
        )
        for batch in batched(found.all(), 200):
            for row in await db.scalars(select(model).where(model.id.in_(batch))):
                row.sources = [
                    {**s, "content": ""} if s["document_id"] == document_id else s
                    for s in row.sources
                ]
            await db.flush()


@router.delete("/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    blob: BlobServiceClient = Depends(get_blob_service),
    search: SearchClient = Depends(get_search_client),
    settings: Settings = Depends(get_settings),
    user_id: str | None = Depends(get_current_user),
) -> None:
    doc = await db.get(Document, document_id)
    if doc is None or not owns(doc, user_id):
        raise HTTPException(status_code=404, detail="Dokument nie istnieje.")
    # Deleting during ingest would orphan chunks in AI Search, but an abandoned job must not
    # leave a document that can never be removed.
    if doc.status in ("pending", "processing") and not await db.scalar(
        select(stale_documents()).where(Document.id == document_id)
    ):
        raise HTTPException(
            status_code=409,
            detail="Dokument jest jeszcze przetwarzany. Spróbuj ponownie za chwilę.",
        )
    filename, chunk_count = doc.filename, doc.chunk_count
    await db.commit()  # ends the read, so the Azure calls below hold no DB connection
    chunk_result, blob_result = await asyncio.gather(
        delete_document_chunks(search, str(document_id), chunk_count),
        delete_file(blob, settings.azure_storage_container, blob_name_for(document_id, filename)),
        return_exceptions=True,
    )
    errors = [r for r in (chunk_result, blob_result) if isinstance(r, Exception)]
    if errors:
        logging.getLogger(__name__).error("Partial delete failure for %s: %s", document_id, errors)
        raise HTTPException(
            status_code=502, detail="Nie udało się w pełni usunąć dokumentu. Spróbuj ponownie."
        )
    # Locked, so an answer being saved right now either finishes first or sees the row gone.
    doc = await db.get(Document, document_id, with_for_update=True)
    if doc is None:  # a parallel delete finished first
        return
    await _erase_saved_fragments(db, doc)
    await db.delete(doc)
    await db.commit()
    await invalidate_search_cache(doc.user_id)
