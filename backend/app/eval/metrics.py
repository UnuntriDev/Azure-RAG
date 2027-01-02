"""RAG metrics, each returning float in [0, 1].

Checked by string comparison, so they repeat exactly for the same answer:
hit:               the fragments with the answer were among the retrieved ones
correct:           the answer has every expected value; without an answer in the documents, it is
                   the sentence that says so and nothing more

Scored by an LLM judge:
faithfulness:      fraction of answer claims supported by retrieved context
answer_relevancy:  cosine similarity of the question to questions generated from the answer
context_precision: average precision, i.e. whether relevant chunks rank near the top
context_recall:    fraction of ground-truth claims covered by context
"""

import math
import re

from openai import AsyncAzureOpenAI
from pydantic import BaseModel, Field

from app.eval.golden_set import GoldenQuestion
from app.services.generation.prompts import NOT_FOUND_MESSAGE
from app.services.ingestion.embedder import embed_texts


def _squash(text: str) -> str:
    return "".join(text.split()).casefold()


def _contains(text: str, phrase: str) -> bool:
    """Ignores case, spaces and line breaks."""
    return _squash(phrase) in _squash(text)


def hit(gq: GoldenQuestion, chunks: list[dict]) -> float:
    return float(
        all(
            any(c["filename"] == source and _contains(c["content"], phrase) for c in chunks)
            for source, phrase in gq.evidence.items()
        )
    )


def _states(text: str, value: str) -> bool:
    """`value` matches as a whole: 6 is not in "16", "60" or "6,5", but it is in "6,00"."""
    text = re.sub(r"(?<=\d)\s(?=\d{3}(?!\d))", "", text)  # 5 602 -> 5602
    text = " ".join(text.split())
    whole = rf"(?<![\w.,])(?:{value})(?!\d|[.,:](?!00)\d)"
    return re.search(whole, text, re.IGNORECASE) is not None


def correct(gq: GoldenQuestion, answer: str) -> float:
    if not gq.evidence:  # a guess added after the refusal is still a made-up answer
        return float(_squash(answer) == _squash(NOT_FOUND_MESSAGE))
    refused = _contains(answer, NOT_FOUND_MESSAGE)
    answer = re.sub(r"\[[^\]]*\]", "", answer)  # citations hold numbers of their own
    return float(not refused and all(_states(answer, value) for value in gq.expected))


class _Statements(BaseModel):
    statements: list[str] = Field(description="Lista atomowych, samodzielnych twierdzeń")


class _Verdict(BaseModel):
    statement: str
    supported: bool = Field(description="true, jeśli twierdzenie wynika z kontekstu")


class _Verdicts(BaseModel):
    verdicts: list[_Verdict]


class _ContextVerdicts(BaseModel):
    # one bool per fragment, in order
    relevant: list[bool] = Field(
        description="Dla każdego fragmentu po kolei: czy jest przydatny do odpowiedzi (true/false)"
    )


class _GeneratedQuestions(BaseModel):
    questions: list[str] = Field(description="Pytania, na które ta odpowiedź jest odpowiedzią")


async def _parse(client: AsyncAzureOpenAI, deployment: str, system: str, user: str, schema):
    completion = await client.beta.chat.completions.parse(
        model=deployment,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format=schema,
        temperature=0,
    )
    parsed = completion.choices[0].message.parsed
    if parsed is None:
        raise ValueError("Judge nie zwrócił ustrukturyzowanej odpowiedzi.")
    return parsed


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def faithfulness(
    client: AsyncAzureOpenAI, deployment: str, answer: str, contexts: list[str]
) -> float:
    """Fraction of answer claims that are supported by the retrieved context."""
    stmts = await _parse(
        client,
        deployment,
        "Rozbij podaną odpowiedź na listę atomowych twierdzeń (każde to jedno proste zdanie).",
        f"Odpowiedź:\n{answer}",
        _Statements,
    )
    if not stmts.statements:
        return 0.0

    context = "\n".join(contexts)
    numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(stmts.statements, 1))
    verds = await _parse(
        client,
        deployment,
        "Dla każdego twierdzenia oceń, czy MOŻNA je wywnioskować WYŁĄCZNIE z podanego "
        "kontekstu. Zwróć werdykt true/false dla każdego.",
        f"Kontekst:\n{context}\n\nTwierdzenia:\n{numbered}",
        _Verdicts,
    )
    if not verds.verdicts:
        return 0.0
    return sum(1 for v in verds.verdicts if v.supported) / len(verds.verdicts)


async def context_recall(
    client: AsyncAzureOpenAI, deployment: str, ground_truth: str, contexts: list[str]
) -> float:
    """Fraction of ground-truth claims that can be attributed to the retrieved context."""
    stmts = await _parse(
        client,
        deployment,
        "Rozbij wzorcową odpowiedź na listę atomowych twierdzeń.",
        f"Wzorcowa odpowiedź:\n{ground_truth}",
        _Statements,
    )
    if not stmts.statements:
        return 0.0

    context = "\n".join(contexts)
    numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(stmts.statements, 1))
    verds = await _parse(
        client,
        deployment,
        "Dla każdego twierdzenia oceń, czy znajduje potwierdzenie w podanym kontekście.",
        f"Kontekst:\n{context}\n\nTwierdzenia:\n{numbered}",
        _Verdicts,
    )
    if not verds.verdicts:
        return 0.0
    return sum(1 for v in verds.verdicts if v.supported) / len(verds.verdicts)


async def context_precision(
    client: AsyncAzureOpenAI,
    deployment: str,
    question: str,
    ground_truth: str,
    contexts: list[str],
) -> float:
    """Average precision: are the relevant fragments ranked near the top?"""
    if not contexts:
        return 0.0
    numbered = "\n\n".join(f"[{i}]\n{c}" for i, c in enumerate(contexts, 1))
    verds = await _parse(
        client,
        deployment,
        "Oceń każdy fragment po kolei: czy jest przydatny do udzielenia wzorcowej odpowiedzi "
        "na pytanie? Zwróć listę true/false w tej samej kolejności co fragmenty.",
        f"Pytanie: {question}\nWzorcowa odpowiedź: {ground_truth}\n\nFragmenty:\n{numbered}",
        _ContextVerdicts,
    )
    rel = [1 if r else 0 for r in verds.relevant][: len(contexts)]
    total_relevant = sum(rel)
    if total_relevant == 0:
        return 0.0
    hits = 0
    ap = 0.0
    for i, r in enumerate(rel, 1):
        if r:
            hits += 1
            ap += hits / i
    return ap / total_relevant


async def answer_relevancy(
    client: AsyncAzureOpenAI,
    embedding_deployment: str,
    judge_deployment: str,
    question: str,
    answer: str,
) -> float:
    """Mean cosine similarity between the question and questions generated from the answer."""
    gen = await _parse(
        client,
        judge_deployment,
        "Wygeneruj 3 pytania, na które poniższa odpowiedź byłaby trafną odpowiedzią.",
        f"Odpowiedź:\n{answer}",
        _GeneratedQuestions,
    )
    if not gen.questions:
        return 0.0
    embeddings = await embed_texts(client, embedding_deployment, [question, *gen.questions])
    base, generated = embeddings[0], embeddings[1:]
    return sum(_cosine(base, e) for e in generated) / len(generated)
