"""
OpenAI embedding service using text-embedding-3-small (1536 dims).
"""
from __future__ import annotations

import logging
import os
from typing import List

import openai

logger = logging.getLogger(__name__)

_MODEL = "text-embedding-3-small"
_DIMS = 1536
_BATCH_MAX = 100


def _client() -> openai.OpenAI:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY environment variable is not set")
    return openai.OpenAI(api_key=api_key)


def get_embedding(text: str) -> list[float]:
    """
    Embed a single text string using text-embedding-3-small.

    Returns a 1536-dimensional float list, or an empty list on any error.
    """
    if not text or not text.strip():
        return []

    try:
        client = _client()
        response = client.embeddings.create(
            model=_MODEL,
            input=text.replace("\n", " "),
            dimensions=_DIMS,
        )
        return response.data[0].embedding
    except Exception as exc:
        logger.error("get_embedding failed: %s", exc)
        return []


def get_embeddings_batch(texts: list[str]) -> list[list[float]]:
    """
    Batch embed up to _BATCH_MAX texts at once using text-embedding-3-small.

    Returns a list of 1536-dim float lists, one per input text. Entries for
    texts that fail (or are empty) are returned as empty lists so the result
    list always has the same length as the input list.
    """
    if not texts:
        return []

    results: list[list[float]] = [[] for _ in texts]

    # Identify non-empty texts and their original indices
    indexed_texts: list[tuple[int, str]] = [
        (i, t.replace("\n", " "))
        for i, t in enumerate(texts)
        if t and t.strip()
    ]

    if not indexed_texts:
        return results

    try:
        client = _client()

        # Process in batches of _BATCH_MAX
        for batch_start in range(0, len(indexed_texts), _BATCH_MAX):
            batch = indexed_texts[batch_start : batch_start + _BATCH_MAX]
            batch_indices = [item[0] for item in batch]
            batch_texts = [item[1] for item in batch]

            response = client.embeddings.create(
                model=_MODEL,
                input=batch_texts,
                dimensions=_DIMS,
            )

            # OpenAI returns embeddings in the same order as the input
            for response_idx, embedding_obj in enumerate(response.data):
                original_idx = batch_indices[response_idx]
                results[original_idx] = embedding_obj.embedding

    except Exception as exc:
        logger.error("get_embeddings_batch failed: %s", exc)
        # Fall back: try one-by-one for remaining texts
        for original_idx, text in indexed_texts:
            if not results[original_idx]:
                results[original_idx] = get_embedding(text)

    return results
