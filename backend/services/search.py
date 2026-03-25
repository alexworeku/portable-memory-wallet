"""
Hybrid search with Reciprocal Rank Fusion (RRF).

Combines vector similarity search (pgvector) and full-text search (PostgreSQL
tsvector) across canvas_chunks, canvas_quiz_questions, and memory_records.
Results are fused using RRF: score = 1 / (60 + rank) summed across result lists.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from backend import db
from backend.services.embeddings import get_embedding

logger = logging.getLogger(__name__)

# RRF constant — standard value from the original paper
_RRF_K = 60


# ---------------------------------------------------------------------------
# Individual search functions
# ---------------------------------------------------------------------------

def vector_search_chunks(
    learner_id: str,
    embedding: list[float],
    limit: int = 20,
) -> list[dict[str, Any]]:
    """
    Vector similarity search over canvas_chunks using pgvector <=> operator.

    Returns rows sorted by ascending cosine distance (closest first).
    """
    if not embedding:
        return []

    sql = """
        SELECT
            id::TEXT,
            chunk_text,
            heading,
            course_name,
            content_type,
            metadata,
            (embedding <=> %s::vector) AS distance
        FROM canvas_chunks
        WHERE learner_id = %s
          AND embedding IS NOT NULL
        ORDER BY distance ASC
        LIMIT %s
    """
    try:
        rows = db.query(sql, (embedding, learner_id, limit))
        return rows
    except Exception as exc:
        logger.error("vector_search_chunks failed: %s", exc)
        return []


def fts_search_chunks(
    learner_id: str,
    query: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """
    Full-text search over canvas_chunks.fts_index using websearch_to_tsquery
    for safe parsing of arbitrary user queries, plus ts_rank for scoring.
    """
    if not query or not query.strip():
        return []

    sql = """
        SELECT
            id::TEXT,
            chunk_text,
            heading,
            course_name,
            content_type,
            metadata,
            ts_rank(fts_index, websearch_to_tsquery('english', %s)) AS rank
        FROM canvas_chunks
        WHERE learner_id = %s
          AND fts_index @@ websearch_to_tsquery('english', %s)
        ORDER BY rank DESC
        LIMIT %s
    """
    try:
        rows = db.query(sql, (query, learner_id, query, limit))
        return rows
    except Exception as exc:
        logger.error("fts_search_chunks failed: %s", exc)
        return []


def vector_search_memory(
    learner_id: str,
    embedding: list[float],
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Vector similarity search over memory_records using pgvector <=> operator.

    Only searches active records.
    """
    if not embedding:
        return []

    sql = """
        SELECT
            id::TEXT,
            signal_type,
            subject,
            content,
            evidence,
            confidence,
            durability,
            source,
            tags,
            (embedding <=> %s::vector) AS distance
        FROM memory_records
        WHERE learner_id = %s
          AND status = 'active'
          AND embedding IS NOT NULL
        ORDER BY distance ASC
        LIMIT %s
    """
    try:
        rows = db.query(sql, (embedding, learner_id, limit))
        return rows
    except Exception as exc:
        logger.error("vector_search_memory failed: %s", exc)
        return []


def _vector_search_quiz(
    learner_id: str,
    embedding: list[float],
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Vector similarity search over canvas_quiz_questions.
    """
    if not embedding:
        return []

    sql = """
        SELECT
            q.id::TEXT,
            q.question_text,
            q.student_answer,
            q.correct_answer,
            q.is_correct,
            q.feedback,
            q.course_id,
            a.course_name,
            a.assignment_title,
            (q.embedding <=> %s::vector) AS distance
        FROM canvas_quiz_questions q
        LEFT JOIN canvas_assessments a
               ON a.id = q.assessment_id
        WHERE q.learner_id = %s
          AND q.embedding IS NOT NULL
        ORDER BY distance ASC
        LIMIT %s
    """
    try:
        rows = db.query(sql, (embedding, learner_id, limit))
        return rows
    except Exception as exc:
        logger.error("_vector_search_quiz failed: %s", exc)
        return []


def _ilike_search_memory(
    learner_id: str,
    query: str,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Case-insensitive substring search on memory_records.content.
    Used as a text-search fallback / additional signal for RRF.
    """
    if not query or not query.strip():
        return []

    sql = """
        SELECT
            id::TEXT,
            signal_type,
            subject,
            content,
            evidence,
            confidence,
            durability,
            source,
            tags
        FROM memory_records
        WHERE learner_id = %s
          AND status = 'active'
          AND content ILIKE %s
        ORDER BY updated_at DESC
        LIMIT %s
    """
    try:
        rows = db.query(sql, (learner_id, f"%{query}%", limit))
        return rows
    except Exception as exc:
        logger.error("_ilike_search_memory failed: %s", exc)
        return []


# ---------------------------------------------------------------------------
# RRF fusion
# ---------------------------------------------------------------------------

def _rrf_score(rank: int, k: int = _RRF_K) -> float:
    """Reciprocal Rank Fusion score for a result at 0-based position `rank`."""
    return 1.0 / (k + rank + 1)


def _normalise_chunk_row(row: dict[str, Any]) -> dict[str, Any]:
    metadata = row.get("metadata") or {}
    return {
        "source": "canvas_chunk",
        "id": row["id"],
        "score": 0.0,  # filled in by RRF
        "text": row.get("chunk_text") or "",
        "title": row.get("heading") or metadata.get("title") or "",
        "course_name": row.get("course_name") or "",
        "content_type": row.get("content_type") or "",
        "signal_type": "",
        "metadata": metadata,
    }


def _normalise_quiz_row(row: dict[str, Any]) -> dict[str, Any]:
    parts = []
    if row.get("question_text"):
        parts.append(f"Q: {row['question_text']}")
    if row.get("student_answer"):
        parts.append(f"Student answered: {row['student_answer']}")
    if row.get("correct_answer"):
        parts.append(f"Correct answer: {row['correct_answer']}")
    if row.get("feedback"):
        parts.append(f"Feedback: {row['feedback']}")
    text = "\n".join(parts)

    return {
        "source": "quiz_question",
        "id": row["id"],
        "score": 0.0,
        "text": text,
        "title": row.get("assignment_title") or "",
        "course_name": row.get("course_name") or "",
        "content_type": "quiz",
        "signal_type": "mastery" if row.get("is_correct") else "gap",
        "metadata": {
            "is_correct": row.get("is_correct"),
            "course_id": row.get("course_id"),
        },
    }


def _normalise_memory_row(row: dict[str, Any]) -> dict[str, Any]:
    subject = row.get("subject") or {}
    if isinstance(subject, str):
        # Shouldn't happen with RealDictCursor + JSONB, but guard anyway
        import json
        try:
            subject = json.loads(subject)
        except Exception:
            subject = {}

    return {
        "source": "memory",
        "id": row["id"],
        "score": 0.0,
        "text": row.get("content") or "",
        "title": subject.get("topic") or "",
        "course_name": subject.get("course_ref") or "",
        "content_type": "",
        "signal_type": row.get("signal_type") or "",
        "metadata": {
            "confidence": row.get("confidence"),
            "durability": row.get("durability"),
            "source": row.get("source"),
            "tags": row.get("tags") or [],
            "evidence": row.get("evidence"),
        },
    }


def hybrid_search(
    learner_id: str,
    query: str,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Hybrid search combining vector similarity and full-text search across
    canvas_chunks, canvas_quiz_questions, and memory_records.

    Fuses result lists using Reciprocal Rank Fusion (RRF) with k=60.

    Parameters
    ----------
    learner_id:
        The learner whose data to search.
    query:
        Free-text query string.
    limit:
        Maximum number of results to return.

    Returns
    -------
    List of result dicts sorted by descending RRF score, each containing:
        source, id, score, text, title, course_name,
        content_type, signal_type, metadata
    """
    if not query or not query.strip():
        return []

    # 1. Obtain query embedding (may be empty if OpenAI is unavailable)
    embedding = get_embedding(query)

    # 2. Run all searches
    result_lists: list[list[dict[str, Any]]] = []

    # Vector search — canvas chunks
    if embedding:
        vec_chunks = vector_search_chunks(learner_id, embedding, limit=20)
        result_lists.append(
            [_normalise_chunk_row(r) for r in vec_chunks]
        )

    # FTS search — canvas chunks
    fts_chunks = fts_search_chunks(learner_id, query, limit=20)
    result_lists.append(
        [_normalise_chunk_row(r) for r in fts_chunks]
    )

    # Vector search — quiz questions
    if embedding:
        vec_quiz = _vector_search_quiz(learner_id, embedding, limit=10)
        result_lists.append(
            [_normalise_quiz_row(r) for r in vec_quiz]
        )

    # Vector search — memory records
    if embedding:
        vec_memory = vector_search_memory(learner_id, embedding, limit=10)
        result_lists.append(
            [_normalise_memory_row(r) for r in vec_memory]
        )

    # ILIKE text search — memory records
    ilike_memory = _ilike_search_memory(learner_id, query, limit=10)
    result_lists.append(
        [_normalise_memory_row(r) for r in ilike_memory]
    )

    # 3. RRF fusion
    # Accumulate scores keyed by (source, id)
    scores: dict[tuple[str, str], float] = {}
    # Keep the first-seen normalised row for each (source, id)
    rows_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    for result_list in result_lists:
        for rank, row in enumerate(result_list):
            key = (row["source"], row["id"])
            scores[key] = scores.get(key, 0.0) + _rrf_score(rank)
            if key not in rows_by_key:
                rows_by_key[key] = row

    # 4. Sort by descending RRF score and attach final score
    sorted_keys = sorted(scores.keys(), key=lambda k: scores[k], reverse=True)

    output: list[dict[str, Any]] = []
    for key in sorted_keys[:limit]:
        row = dict(rows_by_key[key])
        row["score"] = round(scores[key], 6)
        output.append(row)

    return output
