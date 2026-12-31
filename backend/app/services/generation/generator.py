"""Answer generation."""

import logging

from openai import AsyncAzureOpenAI, OpenAIError

from app.services.generation.prompts import SYSTEM_PROMPT
from app.services.tokenizer import encode

TEMPERATURE = 0.1  # low, for repeatable answers
MAX_CONTEXT_TOKENS = 5000  # fits TOP_K full fragments
MAX_ANSWER_TOKENS = 2048

logger = logging.getLogger(__name__)


def build_messages(
    question: str,
    chunks: list[dict],
    history: list[dict] | None = None,
    system_prompt: str | None = None,
    max_context_tokens: int = MAX_CONTEXT_TOKENS,
) -> list[dict]:
    """System prompt + optional history + user turn with numbered context fragments.

    Chunks are added in order until the token budget runs out. The rest are dropped.
    """
    context_parts: list[str] = []
    total = 0
    for i, c in enumerate(chunks, start=1):
        part = f"[{i}] ({c['filename']}, {c['location']})\n{c['content']}"
        tokens = len(encode(part))
        if total + tokens > max_context_tokens:
            break
        context_parts.append(part)
        total += tokens

    context = "\n\n".join(context_parts)
    messages: list[dict] = [{"role": "system", "content": system_prompt or SYSTEM_PROMPT}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": f"Fragmenty:\n{context}\n\nPytanie: {question}"})
    return messages


async def generate_answer(
    client: AsyncAzureOpenAI,
    deployment: str,
    question: str,
    chunks: list[dict],
    system_prompt: str | None = None,
) -> str:
    response = await client.chat.completions.create(
        model=deployment,
        messages=build_messages(question, chunks, system_prompt=system_prompt),
        temperature=TEMPERATURE,
        max_tokens=MAX_ANSWER_TOKENS,
    )
    return (response.choices[0].message.content or "").strip()


_STANDALONE_PROMPT = (
    "Dostajesz ostatnią wymianę z rozmowy i nowe pytanie użytkownika. Przepisz nowe pytanie tak, "
    "żeby było zrozumiałe bez rozmowy: wstaw to, do czego się odnosi. Jeśli jest już samodzielne "
    "albo dotyczy innego tematu, zwróć je bez zmian. Zwróć tylko pytanie, nie odpowiadaj na nie."
)


async def standalone_question(
    client: AsyncAzureOpenAI, deployment: str, history: list[dict], question: str
) -> str:
    """A follow-up such as "A w umowie B?" rewritten so that a search for it alone finds something.

    Searching the previous question together with the new one was measured to replace three of
    the five results once the topic changes. Only a help for the search: when the call fails or
    its reply is cut off, the question is searched as asked.
    """
    exchange = "\n".join(f"{m['role']}: {m['content'][:500]}" for m in history[-2:])
    try:
        response = await client.chat.completions.create(
            model=deployment,
            messages=[
                {"role": "system", "content": _STANDALONE_PROMPT},
                {"role": "user", "content": f"{exchange}\n\nNowe pytanie: {question}"},
            ],
            temperature=0,
            max_tokens=200,
            timeout=10,
        )
    except OpenAIError as exc:
        logger.warning("question_rewrite_failed: %s", type(exc).__name__)
        return question
    choice = response.choices[0]
    if choice.finish_reason == "length":
        return question
    return (choice.message.content or "").strip() or question
