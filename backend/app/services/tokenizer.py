"""Shared tiktoken encoding for chunking and token budgets."""

import functools

import tiktoken


@functools.cache
def _get_encoding() -> tiktoken.Encoding:
    try:
        return tiktoken.encoding_for_model("gpt-4o-mini")
    except KeyError:  # older tiktoken without the alias
        return tiktoken.get_encoding("o200k_base")


def encode(text: str) -> list[int]:
    """Encode user or document text.

    By default tiktoken raises on strings such as "<|endoftext|>". Here they can only come
    from users and their files, so they are encoded as ordinary text.
    """
    return _get_encoding().encode(text, disallowed_special=())


def decode(tokens: list[int]) -> str:
    return _get_encoding().decode(tokens)
