"""How many people can chat at once with one backend replica? See compose.yml for how to run it.

Real: the app, sign-in, rate limits, Postgres, Redis, the OpenAI SDK and the streaming.
Fake: the model, the embeddings and the search, which answer after a fixed delay. So the numbers
show what the app itself adds, and nothing about Azure's own speed or limits.
"""

import argparse
import asyncio
import json
import math
import statistics
import time
import uuid

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from app.auth import issue_session
from app.db.models import Document
from app.db.session import SessionLocal
from app.services.storage.search import EMBEDDING_DIM

EMBEDDING_S = 0.05
SEARCH_S = 0.1
FIRST_TOKEN_S = 0.3
TOKENS = 100
TOKEN_S = 0.02
# The model is called once before the answer: the agent asks for a search, classic mode rewrites a
# follow-up question. Only the first question in classic mode goes without, 0.3 s faster.
FASTEST_FIRST_TOKEN_S = FIRST_TOKEN_S + EMBEDDING_S + SEARCH_S + FIRST_TOKEN_S
FASTEST_ANSWER_S = FASTEST_FIRST_TOKEN_S + TOKENS * TOKEN_S

fake_openai = FastAPI()


@fake_openai.post("/openai/deployments/{deployment}/embeddings")
async def embeddings(deployment: str):
    await asyncio.sleep(EMBEDDING_S)
    data = [{"object": "embedding", "index": 0, "embedding": [0.1] * EMBEDDING_DIM}]
    usage = {"prompt_tokens": 1, "total_tokens": 1}
    return {"object": "list", "model": deployment, "data": data, "usage": usage}


@fake_openai.post("/openai/deployments/{deployment}/chat/completions")
async def completions(deployment: str, request: Request):
    asked = await request.json()
    # Its own text every time, or the search cache would answer.
    query = f"Pytanie {uuid.uuid4()}"
    if not asked.get("stream"):  # a follow-up question to rewrite
        await asyncio.sleep(FIRST_TOKEN_S)
        message = {"role": "assistant", "content": query}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        body = {"id": "x", "object": "chat.completion", "created": 0, "model": deployment}
        return body | {"choices": [choice]}

    def piece(delta: dict, finish: str | None = None) -> str:
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        body = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": deployment}
        return f"data: {json.dumps(body | {'choices': [choice]})}\n\n"

    async def tool_call():
        await asyncio.sleep(FIRST_TOKEN_S)
        function = {"name": "search_documents", "arguments": json.dumps({"query": query})}
        call = {"index": 0, "id": f"call_{uuid.uuid4().hex}", "type": "function"}
        yield piece({"role": "assistant", "tool_calls": [call | {"function": function}]})
        yield piece({}, "tool_calls") + "data: [DONE]\n\n"

    async def stream():
        start = time.perf_counter()
        for n in range(TOKENS):
            # Against the clock, so a slow machine does not stretch the model's own time.
            due = start + FIRST_TOKEN_S + n * TOKEN_S
            await asyncio.sleep(max(0, due - time.perf_counter()))
            yield piece({"content": "słowo "})
        yield piece({}, "stop") + "data: [DONE]\n\n"

    searching = asked.get("tools") and asked["messages"][-1]["role"] != "tool"
    return StreamingResponse(tool_call() if searching else stream(), media_type="text/event-stream")


def _document_id(i: int) -> uuid.UUID:
    """The same in the backend and here: the app blanks sources of documents it does not have."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"loadtest-{i}")


class _FakeSearch:
    async def search(self, *, top: int, **_):
        await asyncio.sleep(SEARCH_S)

        async def results():
            for i in range(top):
                yield {
                    "document_id": str(_document_id(i)),
                    "filename": f"plik-{i}.pdf",
                    "page": 1,
                    "chunk_index": i,
                    "content": "Fragment dokumentu o typowej długości. " * 50,
                    "@search.score": 1.0,
                }

        return results()


def backend() -> FastAPI:
    from app.dependencies import get_search_client
    from app.main import app

    app.dependency_overrides[get_search_client] = _FakeSearch
    return app


async def _ask(
    client: httpx.AsyncClient, user: str, agent: bool, conversation: dict
) -> tuple[float, float] | None:
    """Seconds to the first word and to the end of the answer, or None if it failed."""
    start = time.perf_counter()
    first = None
    body = {"question": f"Pytanie {uuid.uuid4()}", "agent": agent, **conversation}
    try:
        async with client.stream("POST", "/api/chat", json=body, headers=_auth(user)) as response:
            async for line in response.aiter_lines():
                if line.startswith('data: {"id":'):
                    conversation["conversation_id"] = json.loads(line[6:])["id"]
                if line == "event: delta" and first is None:
                    first = time.perf_counter() - start
                if line == "event: done" and first is not None:
                    return first, time.perf_counter() - start
    except httpx.HTTPError:
        pass
    return None


def _auth(user: str) -> dict:
    return {"Authorization": f"Bearer {issue_session({'sub': user, 'email': user})}"}


async def _person(client: httpx.AsyncClient, user: str, agent: bool, delay: float) -> list:
    """Three questions in one conversation."""
    await asyncio.sleep(delay)
    conversation: dict = {}
    return [await _ask(client, user, agent, conversation) for _ in range(3)]


async def _add_documents() -> None:
    """One full page of the document list."""
    async with SessionLocal() as db:
        for i in range(50):
            await db.merge(  # a second run finds them there
                Document(
                    id=_document_id(i),
                    filename=f"plik-{i}.pdf",
                    status="indexed",
                    user_id="browser",
                    chunk_count=1,
                )
            )
        await db.commit()


async def _browse(client: httpx.AsyncClient, chats: asyncio.Future) -> list[float | None]:
    """Seconds to open the document list, again and again while the others chat. None: it failed."""
    headers = _auth("browser")
    seconds: list[float | None] = []
    while not chats.done():
        start = time.perf_counter()
        try:
            (await client.get("/api/documents", headers=headers)).raise_for_status()
            seconds.append(time.perf_counter() - start)
        except httpx.HTTPError:
            seconds.append(None)
        await asyncio.sleep(0.2)
    return seconds


def _p95(values: list[float]) -> float:
    if len(values) < 2:
        return values[0] if values else math.nan
    return statistics.quantiles(values, n=20)[-1]


async def main(url: str, agent: bool, levels: list[int]) -> None:
    print(f"{'Agent' if agent else 'Classic'} mode. ", end="")
    print(f"Fastest possible: first word {FASTEST_FIRST_TOKEN_S:.2f} s, ", end="")
    print(f"answer {FASTEST_ANSWER_S:.2f} s\n")
    print("| people | failed | first word p50 / p95 | answer p50 / p95 | list failed | list p95 |")
    print("|---|---|---|---|---|---|")
    await _add_documents()
    limits = httpx.Limits(max_connections=None)
    async with httpx.AsyncClient(base_url=url, timeout=60, limits=limits) as client:
        await _ask(client, "warm-up", agent, {})
        for people in levels:
            # Spread over one answer: people do not all press Enter in the same millisecond.
            chats = asyncio.gather(
                *(
                    _person(client, str(uuid.uuid4()), agent, i / people * FASTEST_ANSWER_S)
                    for i in range(people)
                )
            )
            listing = await _browse(client, chats)  # its last request counts too, however slow
            answers = await chats
            done = [a for person in answers for a in person if a]
            failed = people * 3 - len(done)
            loaded = [s for s in listing if s is not None]
            lists = f"{len(listing) - len(loaded)} of {len(listing)} | {_p95(loaded):.2f} s"
            if not done:
                print(f"| {people} | {failed} of {people * 3} | - | - | {lists} |", flush=True)
                continue
            first, total = zip(*done, strict=True)
            print(
                f"| {people} | {failed} of {people * 3} "
                f"| {statistics.median(first):.2f} / {_p95(first):.2f} s "
                f"| {statistics.median(total):.2f} / {_p95(total):.2f} s "
                f"| {lists} |",
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://backend:8000")
    parser.add_argument("--classic", action="store_true", help="one search, without the agent")
    parser.add_argument("people", nargs="*", type=int, default=[1, 20, 40, 80])
    args = parser.parse_args()
    asyncio.run(main(args.url, not args.classic, args.people))
