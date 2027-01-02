import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.query import Question

Rating = Literal["up", "down"]


class ChatRequest(BaseModel):
    question: Question
    conversation_id: uuid.UUID | None = None
    # True: LangGraph agent with tools. False: one search followed by one answer.
    agent: bool = True
    # Answer-style prompt version (see prompts.PROMPT_VERSIONS); falls back to default if unknown.
    prompt_version: str = "v1"
    # Limits retrieval to these documents. None searches all of the caller's documents,
    # an empty list searches none. The chat page picks from one page of the document list (50).
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: str
    content: str
    sources: list[dict] | None = None
    latency_ms: int | None = None
    rating: Rating | None = None
    created_at: datetime


class RatingRequest(BaseModel):
    rating: Rating | None  # None takes the rating back


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationRead):
    messages: list[MessageRead] = []
