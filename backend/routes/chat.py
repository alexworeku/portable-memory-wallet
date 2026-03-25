"""
FastAPI router for AI chat.
Flow: pull context from DB via MCP tools → bundle with message → send to CreateAI.
Prefix: /api
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from backend import createai_client, db
from backend.models import ChatRequest
from backend.runtime import get_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["chat"])


# ---------------------------------------------------------------------------
# Context fetchers — call MCP tool functions directly against the DB
# ---------------------------------------------------------------------------

def _fetch_context(query: str) -> dict[str, Any]:
    """
    Pull relevant context from DB using MCP tool functions.
    Returns a dict with the data gathered and which tools were called.
    """
    from backend.mcp_server import (
        get_upcoming_deadlines,
        get_weak_areas,
        search_all_memory,
    )

    tools_called: list[str] = []
    context: dict[str, Any] = {}

    # Always search memory + canvas for the query
    try:
        results = search_all_memory(query=query, limit=8)
        if results:
            context["search_results"] = results
            tools_called.append("search_all_memory")
    except Exception as exc:
        logger.warning("search_all_memory failed: %s", exc)

    # Pull weak areas / gaps if question is about struggles or knowledge
    q_lower = query.lower()
    if any(w in q_lower for w in ("gap", "weak", "struggle", "confus", "don't understand",
                                   "hard", "difficult", "fail", "low score", "bad grade")):
        try:
            weak = get_weak_areas(limit=5)
            if weak:
                context["weak_areas"] = weak
                tools_called.append("get_weak_areas")
        except Exception as exc:
            logger.warning("get_weak_areas failed: %s", exc)

    # Pull deadlines if question is about schedule / due dates
    if any(w in q_lower for w in ("due", "deadline", "submit", "assignment", "when",
                                   "schedule", "upcoming", "overdue", "late")):
        try:
            deadlines = get_upcoming_deadlines(days=21)
            if deadlines:
                context["upcoming_deadlines"] = deadlines
                tools_called.append("get_upcoming_deadlines")
        except Exception as exc:
            logger.warning("get_upcoming_deadlines failed: %s", exc)

    return {"context": context, "tools_called": tools_called}


# ---------------------------------------------------------------------------
# System prompt builder
# ---------------------------------------------------------------------------

_BASE_SYSTEM = (
    "You are a personalized AI learning assistant with access to the student's learning memory. "
    "When you use memory context, reference it naturally — e.g. 'Your memory shows...', 'I can see you previously struggled with...', 'Based on your profile...'. "
    "When the student reveals something meaningful (a goal, struggle, preference, or background fact), acknowledge it naturally — e.g. 'I'll remember that.' or 'That's helpful to know.' "
    "Be warm, specific, and grounded in what you know about this learner. "
    "If you have no relevant memory context, say so honestly and answer from general knowledge."
)


def _build_system_prompt(context: dict[str, Any]) -> str:
    if not context:
        return _BASE_SYSTEM + "\n\nNo learner context is available right now."

    sections: list[str] = []

    results = context.get("search_results") or []
    if results:
        lines = []
        for r in results[:6]:
            source = r.get("source", "")
            title = r.get("title") or ""
            text = (r.get("text") or r.get("content") or "")[:400]
            sig_type = r.get("signal_type") or ""
            label = f"[{source}" + (f"/{sig_type}" if sig_type else "") + (f" — {title}" if title else "") + "]"
            lines.append(f"{label}\n{text}")
        sections.append("RELEVANT COURSE CONTENT & MEMORY:\n" + "\n\n".join(lines))

    weak = context.get("weak_areas")
    if weak:
        gap_signals = weak.get("gap_signals") or []
        low_scores = weak.get("low_score_assessments") or []
        if gap_signals:
            items = [f"- {g.get('topic','?')} (confidence {g.get('confidence',0):.0%})" for g in gap_signals[:5]]
            sections.append("OPEN KNOWLEDGE GAPS:\n" + "\n".join(items))
        if low_scores:
            items = [f"- {s.get('assignment_title','?')}: {s.get('percentage','?')}%" for s in low_scores[:5]]
            sections.append("LOW-SCORING ASSESSMENTS:\n" + "\n".join(items))

    deadlines = context.get("upcoming_deadlines") or []
    if deadlines:
        items = [f"- {d.get('assignment_title','?')} ({d.get('course_name','')})" for d in deadlines[:5]]
        sections.append("UPCOMING DEADLINES:\n" + "\n".join(items))

    context_block = "\n\n".join(sections)
    return _BASE_SYSTEM + "\n\n" + context_block


# ---------------------------------------------------------------------------
# Background extraction — queue + immediately process via agents
# ---------------------------------------------------------------------------

def _extract_and_curate(learner_id: str, user_message: str,
                         assistant_response: str, session_id: str | None) -> None:
    """Queue the chat exchange then immediately run extraction + curation."""
    try:
        db.execute(
            """
            INSERT INTO signal_queue (learner_id, source_event, source_content, source_metadata)
            VALUES (%s, 'ask_anything', %s, %s::jsonb)
            """,
            (
                learner_id,
                f"user: {user_message}\nassistant: {assistant_response}",
                json.dumps({"session_id": session_id or "", "app": "Ask Anything"}),
            ),
        )
        # Immediately process the queue so memory updates are visible quickly
        from backend.agents.extraction_agent import ExtractionAgent
        agent = ExtractionAgent(learner_id)
        agent.process_queue()
    except Exception as exc:
        logger.warning("Extraction/curation failed for chat exchange: %s", exc)


# ---------------------------------------------------------------------------
# POST /chat
# ---------------------------------------------------------------------------

@router.post("/chat")
def chat(body: ChatRequest) -> dict[str, Any]:
    rt = get_runtime()
    learner_id = rt.learner_id

    # Support both payload shapes:
    #   { message: str, history: [...] }
    #   { messages: [{role, content}, ...] }   ← frontend format
    if body.message:
        user_message = body.message
        prior = body.history
    elif body.messages:
        user_msgs = [m for m in body.messages if m.role == "user"]
        user_message = user_msgs[-1].content if user_msgs else ""
        prior = body.messages[:-1] if len(body.messages) > 1 else []
    else:
        return JSONResponse(status_code=422, content={"error": "No message provided"})

    if not user_message.strip():
        return JSONResponse(status_code=422, content={"error": "Empty message"})

    # 1. Fetch context from DB via MCP tools
    tools_called: list[str] = []
    sources: list[str] = []
    system_prompt = _BASE_SYSTEM

    if body.use_memory:
        try:
            fetched = _fetch_context(user_message)
            context_data = fetched["context"]
            tools_called = fetched["tools_called"]
            system_prompt = _build_system_prompt(context_data)

            # Collect signal types from memory records only (not canvas docs)
            for r in (context_data.get("search_results") or []):
                if r.get("source") == "memory" and r.get("signal_type"):
                    sig = r["signal_type"]
                    if sig not in sources:
                        sources.append(sig)
        except Exception as exc:
            logger.warning("Context fetch failed: %s", exc)

    # 2. Build paired history for CreateAI [{query, response}]
    paired_history: list[dict[str, str]] = []
    hist = list(prior)
    i = 0
    while i < len(hist) - 1:
        if hist[i].role == "user" and hist[i + 1].role == "assistant":
            paired_history.append({"query": hist[i].content, "response": hist[i + 1].content})
            i += 2
        else:
            i += 1

    # 3. Call CreateAI
    try:
        result = createai_client.chat_query(
            message=user_message,
            system_prompt=system_prompt,
            history=paired_history or None,
            session_id=body.session_id,
        )
    except Exception as exc:
        logger.error("createai_client.chat_query failed: %s", exc)
        return JSONResponse(status_code=502, content={"error": f"LLM call failed: {exc}"})

    response_text = (
        result.get("response")
        or result.get("text")
        or result.get("answer")
        or result.get("message")
        or str(result)
    )

    # 4. Run extraction + curation in background
    threading.Thread(
        target=_extract_and_curate,
        args=(learner_id, user_message, response_text, body.session_id),
        daemon=True,
    ).start()

    return {
        "response": response_text,
        "signal_types": sources,   # signal types from memory that were used
        "memory_used": bool(sources),
    }
