"""The export holds what users wrote, so it may carry no more than a new question needs."""

import json
from datetime import UTC, datetime, timedelta

from app.db.models import Conversation, Message
from app.eval.rated import rated_answers

_START = datetime(2027, 1, 1, tzinfo=UTC)
_SOURCE = {"filename": "umowa.docx", "location": "sekcja: Kary", "content": "SECRET FRAGMENT"}


def _conversation(
    user_id: str, *turns: tuple[str, str, str | None], start: datetime = _START
) -> Conversation:
    messages = []
    for question, answer, rating in turns:
        messages += [
            Message(role="user", content=question),
            Message(role="assistant", content=answer, rating=rating, sources=[_SOURCE]),
        ]
    for minute, message in enumerate(messages):
        message.created_at = start + timedelta(minutes=minute)
    return Conversation(user_id=user_id, messages=messages)


async def test_each_rated_answer_comes_with_its_own_question_and_bad_ones_first(db_session):
    first = (("q1", "a1", "down"), ("q2", "a2", "up"), ("q3", "a3", None))
    # Its messages fall between those of the first conversation.
    second = (("q4", "a4", None), ("q5", "a5", "up"), ("q6", "a6", None))
    db_session.add_all(
        [
            _conversation("user-1", *first),
            _conversation("user-2", *second, start=_START + timedelta(seconds=30)),
        ]
    )
    await db_session.commit()

    rows = await rated_answers(db_session)

    assert [(r["question"], r["answer"], r["rating"]) for r in rows] == [
        ("q1", "a1", "down"),
        ("q5", "a5", "up"),
        ("q2", "a2", "up"),
    ]


async def test_the_export_has_no_fragment_text_and_no_user_id(db_session):
    db_session.add(_conversation("user-1", ("q1", "a1", "down")))
    await db_session.commit()

    rows = await rated_answers(db_session)

    assert rows[0]["sources"] == [{"filename": "umowa.docx", "location": "sekcja: Kary"}]
    assert "SECRET FRAGMENT" not in json.dumps(rows)
    assert "user-1" not in json.dumps(rows)
