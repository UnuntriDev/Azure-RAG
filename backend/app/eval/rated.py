"""Write the answers users rated to a file, as candidates for the golden set.

It only proposes: a person writes the expected answer and adds the question to golden_set.py.
Reads the database in DATABASE_URL.

Run:  uv run python -m app.eval.rated
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models import Message
from app.db.session import SessionLocal, engine
from app.eval.runner import save_report


async def rated_answers(db: AsyncSession) -> list[dict]:
    """Bad ones first, then the newest."""
    earlier = aliased(Message)
    question = (
        select(earlier.content)
        .where(
            earlier.conversation_id == Message.conversation_id,
            earlier.role == "user",
            earlier.created_at < Message.created_at,
        )
        .order_by(earlier.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(question, Message.content, Message.rating, Message.sources)
        .where(Message.role == "assistant", Message.rating.is_not(None))
        .order_by(Message.rating, Message.created_at.desc())  # "down" sorts before "up"
    )
    return [
        {
            "question": asked,
            "answer": answer,
            "rating": rating,
            "sources": [
                {"filename": s["filename"], "location": s["location"]} for s in sources or []
            ],
        }
        for asked, answer, rating, sources in rows
    ]


async def main() -> None:
    try:
        async with SessionLocal() as db:
            rows = await rated_answers(db)
    finally:
        await engine.dispose()
    print(f"Zapisane ocenione odpowiedzi: {len(rows)}, plik: {save_report('rated', rows)}")
    print("Plik zawiera pytania i odpowiedzi użytkowników. Nie dodawaj go do repozytorium.")


if __name__ == "__main__":
    asyncio.run(main())
