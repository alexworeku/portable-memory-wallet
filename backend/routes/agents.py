"""
Agent API routes.

GET  /api/agents/study-recommendations  — Personalized study recommendations
POST /api/agents/infer-from-chat        — Run InteractionAgent on a chat exchange
"""
from __future__ import annotations

from . import RequestContext, Router
from backend import createai_client

router = Router()


def _register(r: Router) -> None:
    r.add("GET",  "/api/agents/study-recommendations", handle_study_recommendations)
    r.add("POST", "/api/agents/infer-from-chat",       handle_infer_from_chat)


_STUDY_COACH_SYSTEM = """
You are an expert academic study coach. Given a student's current learning context,
provide 3-5 specific, actionable study recommendations.

For each recommendation:
1. Identify what to study and why (based on gaps, upcoming deadlines, low mastery)
2. Suggest a specific study technique or approach
3. Estimate time needed

Return a JSON array of recommendations:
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


def handle_study_recommendations(ctx: RequestContext) -> None:
    try:
        # Get full context
        study_ctx = ctx.context_service.get_study_context()
        context_text = study_ctx.get("context_text", "")

        gaps_count     = len(study_ctx.get("knowledge_gaps", []))
        deadline_count = len(study_ctx.get("upcoming_deadlines", []))
        mastery_count  = len(study_ctx.get("mastery", []))

        prompt = (
            f"Student has {gaps_count} knowledge gaps, "
            f"{deadline_count} upcoming deadlines, and {mastery_count} mastered concepts.\n\n"
            f"Context:\n{context_text[:2000]}"
        )

        result = createai_client.chat_query(
            message=prompt,
            model_provider="aws",
            model_name="claude3_5_sonnet",
            system_prompt=_STUDY_COACH_SYSTEM,
        )

        response_text = (
            result.get("response")
            or result.get("text")
            or result.get("answer")
            or "[]"
        )

        # Try to parse as JSON
        import json, re
        recommendations = []
        try:
            recommendations = json.loads(response_text)
        except Exception:
            block = re.search(r"```(?:json)?\s*([\s\S]+?)```", response_text)
            if block:
                try:
                    recommendations = json.loads(block.group(1).strip())
                except Exception:
                    pass
            if not recommendations:
                match = re.search(r"(\[[\s\S]*\])", response_text)
                if match:
                    try:
                        recommendations = json.loads(match.group(1))
                    except Exception:
                        pass

        if not isinstance(recommendations, list):
            recommendations = []

        ctx.send_json(200, {
            "status":          "ok",
            "recommendations": recommendations,
            "context_summary": {
                "knowledge_gaps":     gaps_count,
                "upcoming_deadlines": deadline_count,
                "mastered_concepts":  mastery_count,
            },
        })
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})


def handle_infer_from_chat(ctx: RequestContext) -> None:
    body = ctx.read_body()
    user_message      = str(body.get("user_message", "")).strip()
    assistant_response = str(body.get("assistant_response", "")).strip()
    session_id        = body.get("session_id") or None

    if not user_message or not assistant_response:
        ctx.send_json(400, {"error": "user_message and assistant_response are required"})
        return

    try:
        from backend.agents import InteractionAgent
        agent = InteractionAgent()
        records = agent.infer_from_chat(
            user_message=user_message,
            assistant_response=assistant_response,
            session_id=session_id,
        )

        saved: list[dict] = []
        errors: list[str] = []

        for rec in records:
            try:
                saved_record = ctx.memory_service.upsert_record(
                    domain=rec.domain,
                    schema_type=rec.schema_type,
                    source="chat",
                    source_id=rec.source_id,
                    title=rec.title,
                    structured=rec.structured,
                    summary=rec.summary,
                    tags=rec.tags,
                    confidence=rec.confidence,
                )
                saved.append(saved_record)
            except Exception as exc:
                errors.append(str(exc))

        ctx.send_json(200, {
            "status":   "ok",
            "inferred": [r.to_dict() for r in records],
            "saved":    saved,
            "errors":   errors,
        })
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})
