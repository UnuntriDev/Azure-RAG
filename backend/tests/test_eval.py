"""The golden set is only worth as much as its answers: they have to be in the corpus."""

import pytest

from app.eval import metrics
from app.eval.golden_set import GOLDEN
from app.eval.runner import CORPUS_DIR
from app.services.generation.prompts import NOT_FOUND_MESSAGE
from app.services.ingestion.chunker import chunk_segments
from app.services.ingestion.parsers import parse_document


def test_every_answer_is_in_the_file_the_golden_set_names():
    chunks = [
        {"filename": path.name, "content": chunk.content}
        for path in CORPUS_DIR.iterdir()
        for chunk in chunk_segments(parse_document(path.name, path.read_bytes()))
    ]
    missing = [q.question for q in GOLDEN if q.source and not metrics.hit(q, chunks)]
    assert missing == []


_ANSWERED = next(q for q in GOLDEN if q.expected == ("5602",))
_UNANSWERED = next(q for q in GOLDEN if q.source is None)


@pytest.mark.parametrize(
    ("question", "answer", "score"),
    [
        (_ANSWERED, "Stół kosztuje 5 602 zł [cennik-2026.xlsx, arkusz Meble, w. 2–25].", 1.0),
        (_ANSWERED, "Stół kosztuje 4150 zł.", 0.0),
        (_ANSWERED, NOT_FOUND_MESSAGE, 0.0),
        (_UNANSWERED, NOT_FOUND_MESSAGE, 1.0),
        (_UNANSWERED, "Premia wynosi 1000 zł.", 0.0),
    ],
)
def test_correct_rewards_the_right_value_and_an_honest_refusal(question, answer, score):
    assert metrics.correct(question, answer) == score
