"""Token-based chunking (600 tokens, 80 overlap), per segment so each chunk has one citation.

Polish is token-expensive, so character-based splitting would blow the model's budget.
"""

from dataclasses import dataclass

from app.services.ingestion.parsers import DocumentError, ParsedSegment
from app.services.tokenizer import decode, encode

CHUNK_TOKENS = 600
OVERLAP_TOKENS = 80
MAX_DOCUMENT_CHUNKS = 5000  # about 80 embedding requests


@dataclass
class Chunk:
    content: str
    page: int  # 1-based source ordinal (sort key)
    location: str  # human-readable citation label inherited from the source segment
    chunk_index: int  # 0-based, global across the document


def chunk_segments(
    segments: list[ParsedSegment],
    chunk_tokens: int = CHUNK_TOKENS,
    overlap_tokens: int = OVERLAP_TOKENS,
) -> list[Chunk]:
    step = chunk_tokens - overlap_tokens
    chunks: list[Chunk] = []
    idx = 0

    for seg in segments:
        text = seg.text.strip()
        if not text:
            continue
        tokens = encode(text)

        start = 0
        while start < len(tokens):
            window = tokens[start : start + chunk_tokens]
            content = decode(window).strip()
            if content:
                if idx == MAX_DOCUMENT_CHUNKS:
                    raise DocumentError(
                        "Dokument jest zbyt długi, żeby go zaindeksować. "
                        "Podziel go na mniejsze pliki."
                    )
                chunks.append(
                    Chunk(
                        content=content,
                        page=seg.page,
                        location=seg.location,
                        chunk_index=idx,
                    )
                )
                idx += 1
            if start + chunk_tokens >= len(tokens):
                break
            start += step

    return chunks
