"""Cursor-based pagination helpers.

Cursor format: base64(json({"ts": "<ISO timestamp>", "id": "<uuid>"}))
Ordered by (sort_column DESC, id DESC), so rows sharing a timestamp are never skipped.
"""

import base64
import json
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import Select, and_, bindparam, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import DateTime


def encode_cursor(ts: datetime, row_id: uuid.UUID) -> str:
    payload = json.dumps({"ts": ts.isoformat(), "id": str(row_id)})
    return base64.urlsafe_b64encode(payload.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor))
        ts = datetime.fromisoformat(payload["ts"])
        return ts, uuid.UUID(payload["id"])
    except Exception:
        raise ValueError("Invalid cursor") from None


def apply_cursor(
    query: Select,
    *,
    cursor: str | None,
    sort_column,
    id_column,
    limit: int,
) -> Select:
    """Apply cursor filter + limit to a SELECT ordered by (sort_column DESC, id DESC)."""
    query = query.order_by(sort_column.desc(), id_column.desc())

    if cursor:
        ts, rid = decode_cursor(cursor)
        # Bind a full-precision, tz-aware datetime. Truncated to seconds it would be neither
        # below nor equal to rows from the same second, and those rows would be dropped.
        ts_param = bindparam("cursor_ts", value=ts, type_=DateTime(timezone=True))
        query = query.where(
            or_(
                sort_column < ts_param,
                and_(sort_column == ts_param, id_column < rid),
            )
        )

    return query.limit(limit)


async def paginate(
    db: AsyncSession, query: Select, *, cursor: str | None, sort_column, id_column, limit: int
) -> dict:
    """One page of `query`, newest first, as {"items", "next_cursor"}. A bad cursor is a 400."""
    try:
        page = apply_cursor(
            query, cursor=cursor, sort_column=sort_column, id_column=id_column, limit=limit + 1
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="Nieprawidłowy kursor.") from None
    rows = list((await db.execute(page)).scalars().all())

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor(getattr(rows[-1], sort_column.key), rows[-1].id)
    return {"items": rows, "next_cursor": next_cursor}
