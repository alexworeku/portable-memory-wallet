"""
FastAPI router for pipeline endpoints.
Prefix: /api/pipeline
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend import createai_client, db
from backend.runtime import get_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class InferFromChatRequest(BaseModel):
    user_message: str
    assistant_response: str
    session_id: str | None = None


# ---------------------------------------------------------------------------
# Study recommendations system prompt
# ---------------------------------------------------------------------------

_STUDY_COACH_SYSTEM = """
You are an expert academic study coach. Given a student's current learning signals,
provide 3-5 specific, actionable study recommendations.

For each recommendation:
1. Identify what to study and why (based on gaps, upcoming deadlines, low mastery)
2. Suggest a specific study technique or approach
3. Estimate time needed

Return ONLY a JSON array:
[
  {
    "priority": "high"|"medium"|"low",
    "topic": "...",
    "reason": "...",
    "technique": "...",
    "estimated_minutes": 30,
    "course": "..."
  }
]
"""


def _extract_json_list(text: str) -> list:
    """Try several strategies to extract a JSON list from LLM output."""
    try:
        return json.loads(text)
    except Exception:
        pass
    block = re.search(r"```(?:json)?\s*([\s\S]+?)```", text)
    if block:
        try:
            return json.loads(block.group(1).strip())
        except Exception:
            pass
    match = re.search(r"(\[[\s\S]*\])", text)
    if match:
        try:
            return json.loads(match.group(1))
        except Exception:
            pass
    return []


# ---------------------------------------------------------------------------
# GET /study-recommendations
# ---------------------------------------------------------------------------

@router.get("/study-recommendations")
def study_recommendations() -> dict[str, Any]:
    rt = get_runtime()
    learner_id = rt.learner_id

    try:
        from backend.pipeline.query import MemoryQuery
        query = MemoryQuery(learner_id=learner_id)
        result = query.recommend_study_topics()
        # result has keys: answer, sources, used_memory, intent
        # Parse answer as a JSON list of recommendations if possible
        answer_text = result.get("answer", "")
        if isinstance(answer_text, dict):
            # _llm returns a dict; extract text
            answer_text = (
                answer_text.get("response")
                or answer_text.get("text")
                or answer_text.get("answer")
                or str(answer_text)
            )

        recommendations = _extract_json_list(str(answer_text))
        if not isinstance(recommendations, list):
            recommendations = [{"topic": str(answer_text), "priority": "medium"}]

        return {
            "recommendations": recommendations,
            "sources": result.get("sources", []),
            "used_memory": result.get("used_memory", False),
        }
    except Exception as exc:
        logger.warning("MemoryQuery failed, falling back to direct LLM: %s", exc)

    # Fallback: direct LLM call with memory context from DB
    try:
        gaps = db.query(
            """
            SELECT content, subject->>'topic' AS topic, subject->>'course_ref' AS course_ref
            FROM memory_records
            WHERE learner_id = %s AND signal_type = 'gap' AND status = 'active'
            ORDER BY updated_at DESC LIMIT 20
            """,
            (learner_id,),
        )
        deadlines = db.query(
            """
            SELECT content, subject->>'topic' AS topic, subject->>'course_ref' AS course_ref
            FROM memory_records
            WHERE learner_id = %s AND signal_type = 'goal' AND status = 'active'
            ORDER BY updated_at DESC LIMIT 10
            """,
            (learner_id,),
        )
        mastery = db.query(
            """
            SELECT content, subject->>'topic' AS topic, subject->>'course_ref' AS course_ref
            FROM memory_records
            WHERE learner_id = %s AND signal_type = 'mastery' AND status = 'active'
            ORDER BY updated_at DESC LIMIT 10
            """,
            (learner_id,),
        )
    except Exception as exc:
        logger.error("DB query failed in study-recommendations: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc))

    prompt = (
        f"Student has {len(gaps)} knowledge gaps, "
        f"{len(deadlines)} goal/deadline records, and {len(mastery)} mastered concepts.\n\n"
        "Knowledge Gaps:\n"
        + "\n".join(
            f"- {g.get('topic', '')} ({g.get('course_ref', '')}): {g.get('content', '')}"
            for g in gaps[:10]
        )
        + "\n\nUpcoming Goals/Deadlines:\n"
        + "\n".join(
            f"- {d.get('topic', '')} ({d.get('course_ref', '')}): {d.get('content', '')}"
            for d in deadlines[:5]
        )
        + "\n\nMastered Concepts:\n"
        + "\n".join(
            f"- {m.get('topic', '')} ({m.get('course_ref', '')}): {m.get('content', '')}"
            for m in mastery[:5]
        )
    )

    try:
        result = createai_client.chat_query(
            message=prompt,
            system_prompt=_STUDY_COACH_SYSTEM,
        )
    except Exception as exc:
        logger.error("LLM call failed in study-recommendations: %s", exc)
        raise HTTPException(status_code=502, detail=f"LLM call failed: {exc}")

    response_text = (
        result.get("response")
        or result.get("text")
        or result.get("answer")
        or "[]"
    )
    recommendations = _extract_json_list(response_text)
    if not isinstance(recommendations, list):
        recommendations = []

    return {
        "recommendations": recommendations,
        "context_summary": {
            "knowledge_gaps": len(gaps),
            "upcoming_goals": len(deadlines),
            "mastered_concepts": len(mastery),
        },
    }


# ---------------------------------------------------------------------------
# POST /infer-from-chat
# ---------------------------------------------------------------------------

@router.post("/infer-from-chat")
def infer_from_chat(body: InferFromChatRequest) -> dict[str, Any]:
    rt = get_runtime()
    learner_id = rt.learner_id

    try:
        db.execute(
            """
            INSERT INTO signal_queue (learner_id, source_event, source_content, source_metadata)
            VALUES (%s, 'chat_session', %s, %s::jsonb)
            """,
            (
                learner_id,
                f"user: {body.user_message}\nassistant: {body.assistant_response}",
                json.dumps({"session_id": body.session_id or ""}),
            ),
        )
    except Exception as exc:
        logger.error("Failed to queue chat exchange: %s", exc)
        raise HTTPException(status_code=500, detail=f"Queue failed: {exc}")

    return {"queued": True}


# ---------------------------------------------------------------------------
# POST /process-queue
# ---------------------------------------------------------------------------

@router.post("/process-queue")
def process_queue() -> dict[str, Any]:
    rt = get_runtime()
    learner_id = rt.learner_id

    try:
        from backend.pipeline.extractor import SignalExtractor
        extractor = SignalExtractor(learner_id=learner_id)
        processed = extractor.process_queue()
        return {"processed": processed}
    except Exception as exc:
        logger.error("process_queue failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# GET /audit
# ---------------------------------------------------------------------------

@router.get("/audit")
def run_audit() -> dict[str, Any]:
    rt = get_runtime()
    learner_id = rt.learner_id

    try:
        from backend.pipeline.auditor import MemoryAuditor
        auditor = MemoryAuditor(learner_id=learner_id)
        summary = auditor.run_audit()
        return summary
    except Exception as exc:
        logger.error("run_audit failed: %s", exc)
        # Fallback: basic audit from DB
        logger.warning("MemoryAuditor failed, running basic audit: %s", exc)
        return _basic_audit(learner_id)


def _basic_audit(learner_id: str) -> dict[str, Any]:
    """Fallback audit that queries DB directly."""
    try:
        counts = db.query(
            """
            SELECT signal_type, status, COUNT(*) AS cnt
            FROM memory_records
            WHERE learner_id = %s
            GROUP BY signal_type, status
            ORDER BY signal_type, status
            """,
            (learner_id,),
        )
        queue_pending = db.query_one(
            "SELECT COUNT(*) AS cnt FROM signal_queue WHERE learner_id = %s AND status = 'pending'",
            (learner_id,),
        )
        return {
            "learner_id": learner_id,
            "record_counts_by_type_status": [dict(r) for r in counts],
            "queue_pending": int((queue_pending or {}).get("cnt", 0)),
        }
    except Exception as exc:
        return {"error": str(exc)}
