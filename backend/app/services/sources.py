"""The document fragments saved with an answer."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document


async def blank_deleted_sources(db: AsyncSession, sources: list[dict]) -> list[dict]:
    """Blank fragments of documents that were deleted while the answer was being written."""
    ids = {uuid.UUID(s["document_id"]) for s in sources}
    if not ids:
        return sources
    # The share lock makes a delete wait for this save, so it also erases what is saved here.
    alive = {
        str(i)
        for i in await db.scalars(
            select(Document.id)
            .where(Document.id.in_(ids))
            .with_for_update(read=True, key_share=True)
        )
    }
    return [s if s["document_id"] in alive else {**s, "content": ""} for s in sources]
