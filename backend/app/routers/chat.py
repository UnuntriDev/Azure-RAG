"""SSE streaming chat. Event protocol:
- {"event": "conversation", "data": {"id": "..."}}        sent once, at the start
- {"event": "tool", "data": {"name": "search_documents"}} a tool was called (agent mode)
- {"event": "delta", "data": {"content": "tok"}}          part of the answer
- {"event": "sources", "data": [<Source>, ...]}            after the whole answer
- {"event": "done", "data": {"latency_ms": 123, "message_id": "..."}}  the answer is saved
- {"event": "error", "data": {"detail": "..."}}           something failed
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Sequence

from azure.search.documents.aio import SearchClient
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from langgraph.errors import GraphRecursionError
from openai import AsyncAzureOpenAI
from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import auth_deps, get_current_user, owns, select_owned
from app.config import Settings, get_settings
from app.db.models import Conversation, Message, Trace
from app.db.session import SessionLocal, get_db
from app.dependencies import get_openai_client, get_search_client
from app.observability.tracer import Tracer
from app.pagination import paginate
from app.rate_limit import CHAT_LIMIT, limiter
from app.schemas.chat import ChatRequest, ConversationDetail, ConversationRead, RatingRequest
from app.schemas.pagination import CursorPage
from app.schemas.query import Source
from app.services.agent.graph import AGENT_RECURSION_LIMIT, build_agent, chat_model
from app.services.agent.prompts import agent_prompt
from app.services.agent.tools import build_tools
from app.services.generation.generator import (
    MAX_ANSWER_TOKENS,
    build_messages,
    standalone_question,
)
from app.services.generation.prompts import (
    NOT_FOUND_MESSAGE,
    PROMPT_VERSION,
    PROMPT_VERSIONS,
    get_prompt,
)
from app.services.retrieval.retriever import hybrid_search
from app.services.sources import blank_deleted_sources
from app.services.tokenizer import encode

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"], dependencies=auth_deps())

MAX_HISTORY_TURNS = 10
MAX_HISTORY_TOKENS = 3000
CUT_OFF_NOTE = "\n\n_Odpowiedź została ucięta, bo osiągnęła limit długości._"

# asyncio keeps only weak references to tasks, so a save nobody awaits needs a strong one.
_save_tasks: set[asyncio.Task] = set()


def _sse(event: str, data: dict | list) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _history_from_messages(messages: Sequence[Row]) -> list[dict]:
    """Convert DB messages into OpenAI format: the newest that fit the budget, oldest first."""
    history: list[dict] = []
    total = 0
    for m in reversed(messages):
        tokens = len(encode(m.content))
        if total + tokens > MAX_HISTORY_TOKENS:
            break
        history.insert(0, {"role": m.role, "content": m.content})
        total += tokens
    return history


def _dedupe_sources(chunks: list[dict]) -> list[Source]:
    """The agent may search several times → collapse duplicate chunks (same doc + index)."""
    seen: set[tuple] = set()
    out: list[Source] = []
    for c in chunks:
        key = (c["document_id"], c["chunk_index"])
        if key in seen:
            continue
        seen.add(key)
        out.append(Source(**c))
    return out


async def _save_answer(conversation_id: uuid.UUID, message: Message, trace: Trace) -> bool:
    """Store a finished or interrupted answer in its own short session. False if that failed."""
    try:
        async with SessionLocal() as db:
            message.sources = await blank_deleted_sources(db, message.sources)
            db.add_all([message, trace])
            await db.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(updated_at=func.now())
            )
            await db.commit()
        return True
    except Exception:
        logger.exception("Saving the chat answer failed")
        return False


@router.post("")
@limiter.limit(CHAT_LIMIT)
async def chat(
    request: Request,
    req: ChatRequest,
    db: AsyncSession = Depends(get_db),
    search: SearchClient = Depends(get_search_client),
    openai_client: AsyncAzureOpenAI = Depends(get_openai_client),
    settings: Settings = Depends(get_settings),
    user_id: str | None = Depends(get_current_user),
):
    # Resolve or create conversation
    history: list[dict] = []
    unanswered = False
    if req.conversation_id:
        conv = await db.get(Conversation, req.conversation_id)
        if not conv or not owns(conv, user_id):
            raise HTTPException(status_code=404, detail="Konwersacja nie istnieje.")
        recent = await db.execute(
            select(Message.role, Message.content)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.desc())
            .limit(MAX_HISTORY_TURNS * 2)
        )
        messages = recent.all()[::-1]
        # A retry after a failed answer: the question is already saved.
        unanswered = bool(messages) and messages[-1] == ("user", req.question)
        history = _history_from_messages(messages[:-1] if unanswered else messages)
        conv.updated_at = func.now()  # a new message alone does not trigger the column's onupdate
    else:
        conv = Conversation(user_id=user_id)
        db.add(conv)
        await db.flush()
    conv_id = conv.id

    # Persist user message
    if not unanswered:
        db.add(Message(conversation_id=conv_id, role="user", content=req.question))

    # Auto-title from first user message
    if conv.title is None:
        conv.title = req.question[:80]

    # The commit returns the connection to the pool. get_db stays open until the stream ends, so
    # using `db` after this point would hold a connection for the whole answer.
    await db.commit()

    version = req.prompt_version if req.prompt_version in PROMPT_VERSIONS else PROMPT_VERSION

    async def event_stream():
        start = time.perf_counter()
        tracer = Tracer(
            kind="agent" if req.agent else "rag",
            question=req.question,
            prompt_version=version,
            user_id=user_id,
        )
        full_answer = ""
        cut_off = False
        answer_id = uuid.uuid4()  # chosen here, so the client can be told which message to rate
        chunks: list[dict] = []
        save_task: asyncio.Task[bool] | None = None

        def start_save() -> asyncio.Task[bool]:
            """Save in a separate task, which a client disconnect does not cancel."""
            latency_ms = int((time.perf_counter() - start) * 1000)
            sources = [s.model_dump(mode="json") for s in _dedupe_sources(chunks)]
            task = asyncio.create_task(
                _save_answer(
                    conv_id,
                    Message(
                        id=answer_id,
                        conversation_id=conv_id,
                        role="assistant",
                        content=full_answer,
                        sources=sources,
                        latency_ms=latency_ms,
                    ),
                    tracer.to_model(conversation_id=conv_id),
                )
            )
            _save_tasks.add(task)
            task.add_done_callback(_save_tasks.discard)
            return task

        try:
            yield _sse("conversation", {"id": str(conv_id)})

            doc_ids = [str(d) for d in req.document_ids] if req.document_ids is not None else None

            if req.agent:
                tools = build_tools(search, openai_client, settings, chunks, user_id, doc_ids)
                agent = build_agent(chat_model(settings), tools, agent_prompt(version))
                lc_messages = history + [{"role": "user", "content": req.question}]

                agent_start = time.perf_counter()
                tool_starts: dict[str, tuple[str, float]] = {}
                wants_tool = False
                async for ev in agent.astream_events(
                    {"messages": lc_messages},
                    version="v2",
                    config={"recursion_limit": AGENT_RECURSION_LIMIT},
                ):
                    etype = ev["event"]
                    if etype == "on_tool_start":
                        tool_starts[ev["run_id"]] = (ev["name"], time.perf_counter())
                        yield _sse("tool", {"name": ev["name"]})
                    elif etype == "on_tool_end":
                        name, t = tool_starts.pop(ev["run_id"], (ev.get("name", "tool"), None))
                        if t is not None:
                            tracer.add(f"tool:{name}", int((time.perf_counter() - t) * 1000))
                    elif etype == "on_chat_model_stream":
                        chunk = ev["data"]["chunk"]
                        if reason := chunk.response_metadata.get("finish_reason"):
                            cut_off = reason == "length"  # of the last model call
                        if chunk.content:
                            full_answer += chunk.content
                            yield _sse("delta", {"content": chunk.content})
                    elif etype == "on_chat_model_end":
                        wants_tool = bool(ev["data"]["output"].tool_calls)

                # Out of steps, create_react_agent drops the last tool call and ends as if done.
                if wants_tool:
                    raise GraphRecursionError

                tracer.add(
                    "agent",
                    int((time.perf_counter() - agent_start) * 1000),
                    num_sources=len(_dedupe_sources(chunks)),
                    answer_chars=len(full_answer),
                )
            else:
                ret_start = time.perf_counter()
                # "A w umowie B?" finds nothing by itself. The agent writes its own queries from
                # the history, so it needs no such help.
                search_query = req.question
                if history:
                    search_query = await standalone_question(
                        openai_client, settings.azure_openai_chat_deployment, history, req.question
                    )
                    tracer.add("rewrite", int((time.perf_counter() - ret_start) * 1000))
                    ret_start = time.perf_counter()
                chunks = await hybrid_search(
                    search,
                    openai_client,
                    settings.azure_openai_embedding_deployment,
                    search_query,
                    user_id=user_id,
                    document_ids=doc_ids,
                    semantic_config=settings.azure_search_semantic_config or None,
                )
                tracer.add(
                    "retrieval",
                    int((time.perf_counter() - ret_start) * 1000),
                    num_chunks=len(chunks),
                )
                if not chunks:
                    full_answer = NOT_FOUND_MESSAGE
                    yield _sse("delta", {"content": full_answer})
                else:
                    messages = build_messages(
                        req.question,
                        chunks,
                        history=history or None,
                        system_prompt=get_prompt(version),
                    )
                    gen_start = time.perf_counter()
                    stream = await openai_client.chat.completions.create(
                        model=settings.azure_openai_chat_deployment,
                        messages=messages,
                        temperature=0.1,
                        max_tokens=MAX_ANSWER_TOKENS,
                        stream=True,
                    )
                    async for event in stream:
                        if event.choices:
                            cut_off = event.choices[0].finish_reason == "length"
                            delta = event.choices[0].delta
                            if delta.content:
                                full_answer += delta.content
                                yield _sse("delta", {"content": delta.content})
                    tracer.add(
                        "generation",
                        int((time.perf_counter() - gen_start) * 1000),
                        answer_chars=len(full_answer),
                    )

            if cut_off:  # otherwise an answer stopped mid-sentence looks complete
                full_answer += CUT_OFF_NOTE
                yield _sse("delta", {"content": CUT_OFF_NOTE})

            # ── Shared tail: emit sources, persist, finish ──
            yield _sse("sources", [s.model_dump(mode="json") for s in _dedupe_sources(chunks)])

            latency_ms = int((time.perf_counter() - start) * 1000)
            save_task = start_save()
            if await asyncio.shield(save_task):
                yield _sse("done", {"latency_ms": latency_ms, "message_id": str(answer_id)})
            else:
                yield _sse("error", {"detail": "Nie udało się zapisać odpowiedzi."})

        except Exception as exc:
            logger.exception("SSE stream failed")
            if full_answer and save_task is None:  # keep the part the user has already read
                start_save()
            detail = "Nie udało się wygenerować odpowiedzi. Spróbuj ponownie."
            if isinstance(exc, GraphRecursionError):
                detail = (
                    "Agent wykonał za dużo kroków i nie dokończył odpowiedzi. "
                    "Zadaj prostsze pytanie albo podziel je na części."
                )
            yield _sse("error", {"detail": detail})
        except (asyncio.CancelledError, GeneratorExit):
            # The client went away: keep what was generated so far.
            if full_answer and save_task is None:
                start_save()
            raise

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("", response_model=CursorPage[ConversationRead])
async def list_conversations(
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user_id: str | None = Depends(get_current_user),
) -> dict:
    q = select_owned(Conversation, user_id)
    return await paginate(
        db,
        q,
        cursor=cursor,
        sort_column=Conversation.updated_at,
        id_column=Conversation.id,
        limit=limit,
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: str | None = Depends(get_current_user),
):
    conv = await db.get(
        Conversation, conversation_id, options=[selectinload(Conversation.messages)]
    )
    if not conv or not owns(conv, user_id):
        raise HTTPException(status_code=404, detail="Konwersacja nie istnieje.")
    return conv


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user_id: str | None = Depends(get_current_user),
):
    conv = await db.get(Conversation, conversation_id)
    if not conv or not owns(conv, user_id):
        raise HTTPException(status_code=404, detail="Konwersacja nie istnieje.")
    await db.delete(conv)
    await db.commit()


@router.put("/messages/{message_id}/rating", status_code=204)
async def rate_answer(
    message_id: uuid.UUID,
    req: RatingRequest,
    db: AsyncSession = Depends(get_db),
    user_id: str | None = Depends(get_current_user),
) -> None:
    own_conversations = select_owned(Conversation, user_id).with_only_columns(Conversation.id)
    rated = await db.scalar(
        update(Message)
        .where(
            Message.id == message_id,
            Message.role == "assistant",
            Message.conversation_id.in_(own_conversations),
        )
        .values(rating=req.rating)
        .returning(Message.id)
    )
    if rated is None:
        raise HTTPException(status_code=404, detail="Wiadomość nie istnieje.")
    await db.commit()
