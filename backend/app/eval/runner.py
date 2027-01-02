"""Offline eval runner: score the RAG pipeline against the golden set.

Puts the documents in `corpus/` in a search index of their own, asks every question and deletes
that index. Needs the Azure settings in .env; one run makes about 230 chat calls. A run that is
killed leaves its index, named <index>-eval-<8 characters>, behind.

Run:  uv run python -m app.eval.runner
      uv run python -m app.eval.runner --prompt v2
      uv run python -m app.eval.runner --compare v1 v2
"""

import argparse
import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.config import Settings, get_settings
from app.eval import metrics
from app.eval.golden_set import GOLDEN, GoldenQuestion
from app.services.generation.generator import generate_answer
from app.services.generation.prompts import (
    PROMPT_VERSION,
    PROMPT_VERSIONS,
    format_chunk,
    get_prompt,
)
from app.services.ingestion.chunker import chunk_segments
from app.services.ingestion.embedder import make_openai_client
from app.services.ingestion.indexer import index_chunks
from app.services.ingestion.parsers import parse_document
from app.services.retrieval.retriever import hybrid_search
from app.services.storage.search import OP_TIMEOUT, make_index_client, make_search_client

CORPUS_DIR = Path(__file__).parent / "corpus"
_REPORTS_DIR = Path(__file__).parent / "reports"
_METRIC_KEYS = [
    "hit",
    "correct",
    "refusal",
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
]
# `hit` is not here: the search never sees the prompt, so a change in it is not the prompt's doing.
_COMPARED_KEYS = ("correct", "refusal")


async def _index_corpus(settings: Settings, search) -> None:
    """Returns once every chunk can be found."""
    total = 0
    for path in sorted(CORPUS_DIR.iterdir()):
        chunks = chunk_segments(parse_document(path.name, path.read_bytes()))
        await index_chunks(settings, str(uuid.uuid4()), None, path.name, chunks)
        total += len(chunks)
    for _ in range(30):
        found = await search.search(
            search_text="*", include_total_count=True, top=1, timeout=OP_TIMEOUT
        )
        if await found.get_count() >= total:
            return
        await asyncio.sleep(1)
    raise RuntimeError("The corpus did not become searchable.")


@asynccontextmanager
async def _corpus_index():
    """An index with only the corpus, deleted afterwards. Yields a client for it."""
    settings = get_settings()
    # A name of its own for every run, so that it never deletes an index it did not create.
    name = f"{settings.azure_search_index_name}-eval-{uuid.uuid4().hex[:8]}"
    settings = settings.model_copy(update={"azure_search_index_name": name})
    index_client = make_index_client(settings)
    search = make_search_client(settings)
    try:
        await _index_corpus(settings, search)
        yield search
    finally:
        await index_client.delete_index(name)
        await index_client.close()
        await search.close()


async def _evaluate_one(client, search, settings, gq: GoldenQuestion, system_prompt: str) -> dict:
    chat_deployment = settings.azure_openai_chat_deployment
    embedding_deployment = settings.azure_openai_embedding_deployment

    # The app's search without the semantic ranker, which a new index has no configuration for.
    chunks = await hybrid_search(search, client, embedding_deployment, gq.question, user_id=None)
    # With the names the answer cites: a judge who cannot see them calls every citation made up.
    contexts = [format_chunk(c) for c in chunks]
    answer = await generate_answer(
        client, chat_deployment, gq.question, chunks, system_prompt=system_prompt
    )

    row = {
        "question": gq.question,
        "ground_truth": gq.ground_truth,
        "answer": answer,
        "num_contexts": len(contexts),
    }
    if not gq.evidence:
        return row | {"refusal": metrics.correct(gq, answer)}

    # Sequential: parallel metric calls burst past the rate limit.
    faith = await metrics.faithfulness(client, chat_deployment, answer, contexts)
    ans_rel = await metrics.answer_relevancy(
        client, embedding_deployment, chat_deployment, gq.question, answer
    )
    ctx_prec = await metrics.context_precision(
        client, chat_deployment, gq.question, gq.ground_truth, contexts
    )
    ctx_rec = await metrics.context_recall(client, chat_deployment, gq.ground_truth, contexts)
    return row | {
        "hit": metrics.hit(gq, chunks),
        "correct": metrics.correct(gq, answer),
        "faithfulness": round(faith, 3),
        "answer_relevancy": round(ans_rel, 3),
        "context_precision": round(ctx_prec, 3),
        "context_recall": round(ctx_rec, 3),
    }


def _mean(rows: list[dict], key: str) -> float:
    """Over the questions the metric applies to: one without an answer has only `refusal`."""
    scores = [r[key] for r in rows if key in r]
    return round(sum(scores) / len(scores), 3) if scores else 0.0


async def run(search, prompt_version: str = PROMPT_VERSION) -> dict:
    system_prompt = get_prompt(prompt_version)
    settings = get_settings()
    # Many retries: one run makes dozens of judge calls and hits the rate limit of small tiers.
    client = make_openai_client(settings).with_options(max_retries=8)
    try:
        # Sequential: each question fans out to ~6 metric calls, and running both layers
        # in parallel hits rate limits.
        rows = [await _evaluate_one(client, search, settings, gq, system_prompt) for gq in GOLDEN]
    finally:
        await client.close()

    aggregate = {k: _mean(rows, k) for k in _METRIC_KEYS}
    report = {
        "timestamp": datetime.now(UTC).isoformat(),
        "prompt_version": prompt_version,
        "num_questions": len(rows),
        "aggregate": aggregate,
        "results": rows,
    }

    _print_summary(report, save_report(f"eval_{prompt_version}", report))
    return report


def save_report(name: str, data: dict | list) -> Path:
    _REPORTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    out_path = _REPORTS_DIR / f"{name}_{stamp}.json"
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def lost_and_gained(base: list[dict], other: list[dict]) -> tuple[list[str], list[str]]:
    """Questions that only `base` got right, and those that only `other` did."""
    lost, gained = [], []
    for before, after in zip(base, other, strict=True):
        for key in _COMPARED_KEYS:
            if key in before and before[key] != after[key]:
                changed = lost if after[key] < before[key] else gained
                changed.append(f"{key}: {before['question']}")
    return lost, gained


async def evaluate(versions: list[str]) -> None:
    """Score prompt versions against the golden set and compare the others with the first one."""
    async with _corpus_index() as search:
        reports = [await run(search, v) for v in versions]
    if len(reports) > 1:
        _print_comparison(reports)


def _print_comparison(reports: list[dict]) -> None:
    versions = [r["prompt_version"] for r in reports]
    print("\n" + "=" * 60)
    print(f"PORÓWNANIE PROMPTÓW: {', '.join(versions)}")
    for version, report in zip(versions[1:], reports[1:], strict=True):
        lost, gained = lost_and_gained(reports[0]["results"], report["results"])
        print(f"\n{version} względem {versions[0]}")
        for label, questions in (("Stracone", lost), ("Zyskane", gained)):
            print(f"  {label}: {len(questions) or 'brak'}")
            for question in questions:
                print(f"    {question}")
    header = f"{'średnia':<20}" + "".join(f"{v:>10}" for v in versions)
    print(f"\n{header}")
    print("-" * len(header))
    for k in _METRIC_KEYS:
        print(f"{k:<20}" + "".join(f"{r['aggregate'][k]:>10}" for r in reports))
    print("\nOd faithfulness w dół ocenia model: te wyniki wahają się między uruchomieniami.")


def _print_summary(report: dict, out_path: Path) -> None:
    print(f"\nEwaluacja: prompt {report['prompt_version']}, {report['num_questions']} pytań\n")
    header = f"{'pytanie':<45}" + "".join(f"{k[:9]:>11}" for k in _METRIC_KEYS)
    print(header)
    print("-" * len(header))
    for r in [*report["results"], {"question": "ŚREDNIA"} | report["aggregate"]]:
        q = (r["question"][:42] + "…") if len(r["question"]) > 43 else r["question"]
        print(f"{q:<45}" + "".join(f"{r.get(k, '-'):>11}" for k in _METRIC_KEYS))
    print(f"\nRaport zapisany: {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Eval the RAG pipeline against the golden set.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--prompt", default=PROMPT_VERSION, choices=PROMPT_VERSIONS, help="prompt version to score"
    )
    group.add_argument(
        "--compare", nargs="+", choices=PROMPT_VERSIONS, help="compare versions with the first one"
    )
    args = parser.parse_args()

    asyncio.run(evaluate(args.compare or [args.prompt]))
