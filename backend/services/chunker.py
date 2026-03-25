"""
Recursive text chunker with heading tracking and overlap support.

Uses a rough 4 chars/token estimate. Splits recursively:
  1. Headings (## )
  2. Paragraphs (\n\n)
  3. Sentences (. )
  4. Words ( )
"""
from __future__ import annotations

import re
from typing import Optional


_CHARS_PER_TOKEN = 4


def _token_len(text: str) -> int:
    return max(1, len(text) // _CHARS_PER_TOKEN)


def _chars(tokens: int) -> int:
    return tokens * _CHARS_PER_TOKEN


def _extract_heading(text: str) -> Optional[str]:
    """
    Return the last heading line (starting with #) found in text, or None.
    Used to track which heading a chunk falls under.
    """
    heading = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
    return heading


def _split_by(text: str, separator: str) -> list[str]:
    """Split text by separator, keeping non-empty parts."""
    parts = text.split(separator)
    result = []
    for i, part in enumerate(parts):
        if i < len(parts) - 1:
            # Re-attach the separator so content is preserved
            part = part + separator
        if part.strip():
            result.append(part)
    return result


def _recursive_split(
    text: str,
    max_chars: int,
    separators: list[str],
) -> list[str]:
    """
    Recursively split text into pieces no longer than max_chars characters.
    Tries each separator in order; if a piece is still too long it recurses
    with the next separator.
    """
    if len(text) <= max_chars:
        return [text] if text.strip() else []

    if not separators:
        # Last resort: hard split by character count
        chunks = []
        while text:
            chunks.append(text[:max_chars])
            text = text[max_chars:]
        return chunks

    sep = separators[0]
    remaining_seps = separators[1:]

    parts = _split_by(text, sep)
    if len(parts) <= 1:
        # Separator not found; try next
        return _recursive_split(text, max_chars, remaining_seps)

    result: list[str] = []
    for part in parts:
        if len(part) <= max_chars:
            if part.strip():
                result.append(part)
        else:
            result.extend(_recursive_split(part, max_chars, remaining_seps))
    return result


def chunk_text(
    text: str,
    max_tokens: int = 450,
    overlap_tokens: int = 60,
) -> list[dict]:
    """
    Split *text* into overlapping chunks suitable for embedding.

    Parameters
    ----------
    text:
        The full document text.
    max_tokens:
        Maximum chunk size in (approximate) tokens.
    overlap_tokens:
        Number of tokens from the previous chunk to prepend to the next chunk
        for context continuity.

    Returns
    -------
    list of dicts, each containing:
        text        – chunk content (may include overlap prefix)
        heading     – last Markdown heading seen before this chunk, or None
        chunk_index – 0-based position in the output list
    """
    if not text or not text.strip():
        return []

    max_chars = _chars(max_tokens)
    overlap_chars = _chars(overlap_tokens)

    separators = [
        "## ",   # Markdown h2 headings
        "\n\n",  # Paragraphs
        ". ",    # Sentences
        " ",     # Words
    ]

    raw_chunks = _recursive_split(text, max_chars, separators)

    if not raw_chunks:
        return []

    # Walk chunks, track headings, apply overlap
    results: list[dict] = []
    current_heading: Optional[str] = None
    prev_tail: str = ""  # tail of the previous chunk for overlap

    for idx, chunk in enumerate(raw_chunks):
        # Update heading tracker from content seen so far in this chunk
        found = _extract_heading(chunk)
        if found is not None:
            current_heading = found

        # Build the actual chunk text with overlap prefix
        if prev_tail and idx > 0:
            overlap_prefix = prev_tail[-overlap_chars:] if len(prev_tail) > overlap_chars else prev_tail
            # Only prepend if the overlap text isn't already part of the chunk
            if not chunk.startswith(overlap_prefix.strip()):
                chunk_with_overlap = overlap_prefix + chunk
            else:
                chunk_with_overlap = chunk
        else:
            chunk_with_overlap = chunk

        results.append(
            {
                "text": chunk_with_overlap.strip(),
                "heading": current_heading,
                "chunk_index": idx,
            }
        )

        prev_tail = chunk  # use raw chunk (without overlap) as the source for next overlap

    return results
