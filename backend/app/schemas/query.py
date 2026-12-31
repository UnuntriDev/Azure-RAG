import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

# Postgres cannot store NUL, so a question with one could never be saved.
Question = Annotated[
    str, AfterValidator(lambda s: s.replace("\x00", "")), Field(min_length=1, max_length=2000)
]


class QueryRequest(BaseModel):
    question: Question


class Source(BaseModel):
    """One retrieved chunk surfaced to the UI (expandable fragment + score)."""

    document_id: uuid.UUID
    filename: str
    page: int
    location: str  # citation label (PDF "s. 5" / Excel "arkusz X, w. 2–51" / Word "sekcja: …")
    chunk_index: int
    score: float
    content: str


class QueryResponse(BaseModel):
    answer: str
    sources: list[Source]
    latency_ms: int


class QueryLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    question: str
    answer: str
    sources: list[dict]
    latency_ms: int
    prompt_version: str
    created_at: datetime
