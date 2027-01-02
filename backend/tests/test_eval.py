"""The golden set is only worth as much as its answers: they have to be in the corpus."""

import pytest

from app.eval import metrics
from app.eval.golden_set import GOLDEN, GoldenQuestion
from app.eval.runner import CORPUS_DIR, lost_and_gained
from app.services.generation.prompts import NOT_FOUND_MESSAGE
from app.services.ingestion.chunker import chunk_segments
from app.services.ingestion.parsers import parse_document

_CHUNKS = [
    {"filename": path.name, "content": chunk.content}
    for path in CORPUS_DIR.iterdir()
    for chunk in chunk_segments(parse_document(path.name, path.read_bytes()))
]
_ANSWERABLE = [q for q in GOLDEN if q.evidence]


def test_every_answer_is_in_the_files_the_golden_set_names():
    assert [q.question for q in _ANSWERABLE if not metrics.hit(q, _CHUNKS)] == []


def test_only_one_fragment_counts_as_the_source_of_an_answer():
    # Otherwise a similar row of another order passes for the one the question asks about.
    counts = {
        phrase: sum(
            metrics.hit(q.model_copy(update={"evidence": {source: phrase}}), [chunk])
            for chunk in _CHUNKS
        )
        for q in _ANSWERABLE
        for source, phrase in q.evidence.items()
    }
    assert {phrase: n for phrase, n in counts.items() if n != 1} == {}


def test_a_fragment_that_counts_as_found_holds_the_whole_answer():
    # A table row cut in two is in both fragments, but only one of them has its last column.
    incomplete = [
        q.question
        for q in _ANSWERABLE
        if len(q.evidence) == 1
        for chunk in _CHUNKS
        if metrics.hit(q, [chunk]) and not metrics.correct(q, chunk["content"])
    ]
    assert incomplete == []


def test_the_reference_answers_score_as_correct():
    assert [q.question for q in _ANSWERABLE if not metrics.correct(q, q.ground_truth)] == []


def test_a_comparison_needs_the_fragments_of_both_documents():
    one_side = [c for c in _CHUNKS if c["filename"] == next(iter(_COMPARISON.evidence))]
    assert metrics.hit(_COMPARISON, one_side) == 0.0


def _question(start: str) -> GoldenQuestion:
    return next(q for q in GOLDEN if q.question.startswith(start))


_ANSWERED = _question("Ile kosztuje stół Halny")
_COMPARISON = _question("Porównaj ceny")
_REMOTE_DAYS = _question("Ile dni w miesiącu")
_SHIFT = _question("W jakich godzinach")
_NOTICE = _question("Jaki jest okres wypowiedzenia")
_WARDROBE = _question("Jaki jest czas realizacji szafy")
_MINIMUM_ORDER = _question("Jakie jest minimalne zamówienie")
_UNANSWERED = next(q for q in GOLDEN if not q.evidence)


@pytest.mark.parametrize(
    ("question", "answer", "score"),
    [
        (_ANSWERED, "Stół kosztuje 5 602 zł [cennik-2026.xlsx, arkusz Meble, w. 2–25].", 1.0),
        (_ANSWERED, "Stół kosztuje 4150 zł.", 0.0),
        (_ANSWERED, "Stół kosztuje 5602,00 zł.", 1.0),
        (_ANSWERED, NOT_FOUND_MESSAGE, 0.0),
        (_REMOTE_DAYS, "Do 16 dni w miesiącu.", 0.0),
        (_SHIFT, "Od 14 do 22.", 1.0),
        (_SHIFT, "Od 14:30 do 22:00.", 0.0),
        (_NOTICE, "Dwa tygodnie.", 0.0),
        (_WARDROBE, "35 dni [cennik-2026.xlsx, arkusz Meble, w. 2–45].", 0.0),
        (_COMPARISON, "Bukowa kosztuje 2180 zł, a dębowa 3460 zł.", 1.0),
        (_COMPARISON, "Bukowa kosztuje 3460 zł, a dębowa 2180 zł.", 0.0),
        (_MINIMUM_ORDER, "5 m³.", 1.0),
        (_MINIMUM_ORDER, "5 miesięcy.", 0.0),
        (_UNANSWERED, NOT_FOUND_MESSAGE, 1.0),
        (_UNANSWERED, NOT_FOUND_MESSAGE + " Zwykle premia wynosi 10%.", 0.0),
        (_UNANSWERED, "Premia wynosi 1000 zł.", 0.0),
    ],
)
def test_correct_rewards_the_right_value_and_an_honest_refusal(question, answer, score):
    assert metrics.correct(question, answer) == score


def test_a_comparison_reports_a_lost_question_even_when_the_means_go_up():
    base = [
        {"question": "a", "correct": 1.0, "faithfulness": 0.5},
        {"question": "b", "correct": 0.0, "faithfulness": 0.5},
        {"question": "c", "correct": 0.0, "faithfulness": 0.5},
        {"question": "d", "refusal": 1.0},
    ]
    other = [
        {"question": "a", "correct": 0.0, "faithfulness": 1.0},
        {"question": "b", "correct": 1.0, "faithfulness": 1.0},
        {"question": "c", "correct": 1.0, "faithfulness": 1.0},
        {"question": "d", "refusal": 1.0},
    ]
    assert lost_and_gained(base, other) == (["correct: a"], ["correct: b", "correct: c"])
