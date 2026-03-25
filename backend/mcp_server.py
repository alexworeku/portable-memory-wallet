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


def _learner_id() -> str:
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
    """Combined search across Canvas chunks and memory records."""
    return search_svc.hybrid_search(_learner_id(), query, limit=limit)


def get_learner_signals(
    signal_type: str | None = None,
    topic: str | None = None,
    domain: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Fetch active memory signals filtered by type, topic, or domain."""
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
    confidence: float = 0.6,
    source: str = "external_agent",
) -> dict[str, Any]:
    """
    Write external context into the system.
    Routes through signal queue and Extraction Agent — never directly to memory.
    """
    import json

    db.execute(
        """
        INSERT INTO signal_queue (learner_id, source_event, source_content, source_metadata)
        VALUES (%s, 'mcp_write', %s, %s)
        """,
        (
            _learner_id(),
            content,
            json.dumps({
                "signal_type": signal_type,
                "topic": topic,
                "domain": domain,
                "evidence": evidence,
                "confidence": confidence,
                "source": source,
            }),
        ),
    )
    return {"queued": True, "message": "Observation queued for processing"}


# ---------------------------------------------------------------------------
# FastMCP app setup
# ---------------------------------------------------------------------------

def build_mcp_app():
    if not HAS_FASTMCP:
        raise RuntimeError("fastmcp is not installed — run: pip install fastmcp")

    mcp = FastMCP("Learner Link")

    mcp.tool()(search_canvas)
    mcp.tool()(get_course_outline)
    mcp.tool()(get_upcoming_deadlines)
    mcp.tool()(search_assessment_history)
    mcp.tool()(get_weak_areas)
    mcp.tool()(search_all_memory)
    mcp.tool()(get_learner_signals)
    mcp.tool()(store_observation)

    return mcp


def main() -> None:
    import sys
    from backend import utils
    from backend.runtime import build_runtime_from_env

    utils.load_dotenv()
    build_runtime_from_env()

    # Claude Desktop / stdio mode: python -m backend.mcp_server --stdio
    if "--stdio" in sys.argv:
        _run_stdio()
    else:
        mcp = build_mcp_app()
        port = int(os.getenv("MCP_PORT", "8091"))
        mcp.run(transport="streamable-http", host="127.0.0.1", port=port)


def _run_stdio() -> None:
    """
    Run as a stdio MCP server using the raw mcp package.
    More compatible with Claude Desktop than FastMCP's stdio transport.
    """
    import asyncio
    import json
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp import types as mcp_types

    server = Server("learner-link")

    @server.list_tools()
    async def list_tools() -> list[mcp_types.Tool]:
        return [
            mcp_types.Tool(
                name="search_all_memory",
                description="Search across learner memory signals and course content.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query"},
                        "limit": {"type": "integer", "default": 10},
                    },
                    "required": ["query"],
                },
            ),
            mcp_types.Tool(
                name="get_learner_signals",
                description="Fetch active memory signals, optionally filtered by type or topic.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "signal_type": {"type": "string", "description": "mastery|gap|preference|fact|goal"},
                        "topic": {"type": "string"},
                        "limit": {"type": "integer", "default": 20},
                    },
                },
            ),
            mcp_types.Tool(
                name="get_weak_areas",
                description="Return topics with low scores or open knowledge gap signals.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "default": 10},
                    },
                },
            ),
            mcp_types.Tool(
                name="store_observation",
                description="Save a new observation about the learner to memory.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "What to remember"},
                        "signal_type": {"type": "string", "default": "observation"},
                        "topic": {"type": "string", "default": "general"},
                        "confidence": {"type": "number", "default": 0.7},
                    },
                    "required": ["content"],
                },
            ),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[mcp_types.TextContent]:
        import json as _json
        try:
            if name == "search_all_memory":
                result = search_all_memory(**arguments)
            elif name == "get_learner_signals":
                result = get_learner_signals(**arguments)
            elif name == "get_weak_areas":
                result = get_weak_areas(**arguments)
            elif name == "store_observation":
                result = store_observation(**arguments)
            else:
                result = {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            result = {"error": str(exc)}

        return [mcp_types.TextContent(type="text", text=_json.dumps(result, default=str))]

    async def run():
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())

    asyncio.run(run())
