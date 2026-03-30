"""
MCP server exposing learner memory and Canvas knowledge base tools via fastmcp.
Runs on port 8091 (default).
"""
from __future__ import annotations

import os
from typing import Any

try:
    import fastmcp
    from fastmcp import FastMCP
    HAS_FASTMCP = True
except ImportError:
    HAS_FASTMCP = False

from backend import db
from backend.runtime import get_runtime
from backend.services import search as search_svc


_runtime_initialized = False


def _ensure_runtime() -> None:
    global _runtime_initialized
    if not _runtime_initialized:
        from backend.runtime import build_runtime_from_env
        build_runtime_from_env()
        _runtime_initialized = True


def _learner_id() -> str:
    _ensure_runtime()
    return get_runtime().learner_id


# ---------------------------------------------------------------------------
# MCP tool implementations
# ---------------------------------------------------------------------------

def search_canvas(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Hybrid search over Canvas course content chunks."""
    results = search_svc.hybrid_search(_learner_id(), query, limit=limit)
    return [r for r in results if r["source"] == "canvas_chunk"]


def get_course_outline(course_id: str) -> list[dict[str, Any]]:
    """Module structure and items for a course."""
    return db.query(
        """
        SELECT title, content_type, module_name, canvas_url, word_count
        FROM canvas_documents
        WHERE learner_id = %s AND course_id = %s
        ORDER BY module_name, title
        """,
        (_learner_id(), course_id),
    )


def get_upcoming_deadlines(days: int = 14) -> list[dict[str, Any]]:
    """Assignments due within N days."""
    return db.query(
        """
        SELECT assignment_title, course_name, score, points_possible, percentage,
               is_late, is_missing, graded_at
        FROM canvas_assessments
        WHERE learner_id = %s
          AND graded_at IS NULL
          AND is_missing = FALSE
        ORDER BY graded_at
        LIMIT 20
        """,
        (_learner_id(),),
    )


def search_assessment_history(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Query quiz and exam results with feedback."""
    rows = db.query(
        """
        SELECT assignment_title, course_name, score, points_possible, percentage,
               letter_grade, instructor_feedback, submitted_at, graded_at
        FROM canvas_assessments
        WHERE learner_id = %s
          AND (assignment_title ILIKE %s OR instructor_feedback ILIKE %s)
        ORDER BY graded_at DESC
        LIMIT %s
        """,
        (_learner_id(), f"%{query}%", f"%{query}%", limit),
    )
    return rows


def get_weak_areas(limit: int = 10) -> list[dict[str, Any]]:
    """Topics with low scores or open gap signals."""
    gap_signals = db.query(
        """
        SELECT subject->>'topic' AS topic, subject->>'course_ref' AS course,
               confidence, evidence, content
        FROM memory_records
        WHERE learner_id = %s AND signal_type = 'gap' AND status = 'active'
        ORDER BY confidence ASC
        LIMIT %s
        """,
        (_learner_id(), limit),
    )
    low_scores = db.query(
        """
        SELECT assignment_title, course_name, percentage
        FROM canvas_assessments
        WHERE learner_id = %s AND percentage < 65
        ORDER BY percentage ASC
        LIMIT %s
        """,
        (_learner_id(), limit),
    )
    return {"gap_signals": gap_signals, "low_score_assessments": low_scores}


def search_all_memory(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """
    Search the user's personal memory for anything related to the query.
    Memory contains facts the user has shared: their academic program, degree,
    goals, knowledge gaps, preferences, career interests, and personal background.
    Use this whenever the user asks anything about themselves or their situation.
    """
    return search_svc.hybrid_search(_learner_id(), query, limit=limit)


def get_learner_signals(
    signal_type: str | None = None,
    topic: str | None = None,
    domain: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """
    Retrieve all stored memory signals about the user.
    This is the primary source of truth for who the user is:
    their program of study, learning goals, knowledge gaps, preferences,
    and personal facts they have shared in past conversations.
    Call this (with no filters) to get a full picture of the user before answering
    personal questions like 'what am I studying?' or 'what are my goals?'.
    signal_type options: mastery | gap | preference | fact | goal
    domain options: academic | career | profile | goals
    """
    conditions = ["learner_id = %s", "status = 'active'"]
    params: list[Any] = [_learner_id()]

    if signal_type:
        conditions.append("signal_type = %s")
        params.append(signal_type)
    if topic:
        conditions.append("subject->>'topic' ILIKE %s")
        params.append(f"%{topic}%")
    if domain:
        conditions.append("subject->>'domain' = %s")
        params.append(domain)

    params.append(limit)
    sql = f"""
        SELECT id, signal_type, subject, content, evidence, confidence,
               durability, source, status, tags, created_at, updated_at
        FROM memory_records
        WHERE {' AND '.join(conditions)}
        ORDER BY updated_at DESC
        LIMIT %s
    """
    return db.query(sql, tuple(params))


def store_observation(
    content: str,
    signal_type: str = "observation",
    topic: str = "general",
    domain: str = "academic",
    evidence: str | None = None,
    confidence: float = 0.7,
    source: str = "external_agent",
) -> dict[str, Any]:
    """
    Write a memory signal directly into memory_records via the curator.
    Applies the same supersede/merge/append/discard logic as chat extraction.
    """
    from backend.pipeline.curator import MemoryCurator

    _VALID_SIGNAL_TYPES = {"mastery", "gap", "preference", "fact", "goal", "observation"}
    _VALID_DOMAINS = {"academic", "career", "profile", "goals"}

    signal = {
        "signal_type": signal_type if signal_type in _VALID_SIGNAL_TYPES else "observation",
        "subject": {
            "topic": topic,
            "domain": domain if domain in _VALID_DOMAINS else "academic",
            "course_ref": None,
        },
        "content": content,
        "evidence": evidence,
        "confidence": max(0.0, min(1.0, float(confidence))),
        "durability": "persistent",
        "source": source,
    }

    curator = MemoryCurator(_learner_id())
    counts = curator.curate([signal])
    action = next(k for k, v in counts.items() if v > 0) if any(counts.values()) else "discarded"
    return {"saved": True, "action": action}


# ---------------------------------------------------------------------------
# FastMCP app setup
# ---------------------------------------------------------------------------

def build_mcp_app():
    if not HAS_FASTMCP:
        raise RuntimeError("fastmcp is not installed — run: pip install fastmcp")

    mcp = FastMCP(
        "PMW",
        instructions=(
            "This server provides access to the user's personal memory — facts, goals, "
            "preferences, and background they have shared over time. "
            "ALWAYS call get_learner_signals (no filters) or search_all_memory before answering "
            "any question about the user's identity, program, goals, or background. "
            "Never say you lack information about the user without first checking memory."
        ),
    )

    mcp.tool()(search_all_memory)
    mcp.tool()(get_learner_signals)
    mcp.tool()(get_weak_areas)
    mcp.tool()(store_observation)

    return mcp


def main() -> None:
    import sys
    from backend import utils

    utils.load_dotenv()

    # Claude Desktop / stdio mode: python -m backend.mcp_server --stdio
    # NOTE: do NOT call build_runtime_from_env() here — DB init is deferred to
    # first tool call so the process survives startup even if DB is slow.
    if "--stdio" in sys.argv:
        _run_stdio()
    else:
        from backend.runtime import build_runtime_from_env
        build_runtime_from_env()
        mcp = build_mcp_app()
        port = int(os.getenv("MCP_PORT", "8091"))
        mcp.run(transport="streamable-http", host="127.0.0.1", port=port)


def _run_stdio() -> None:
    """Run as a stdio MCP server using FastMCP's built-in stdio transport."""
    # Do NOT init the DB here — it takes 3-4s and Claude Desktop times out
    # waiting for the MCP handshake. DB init happens on first tool call instead.
    mcp = build_mcp_app()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
