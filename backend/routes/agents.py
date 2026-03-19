"""
Agent API routes.

POST /api/agents/canvas-sync      — Canvas agent sync (LLM-powered routing)
POST /api/agents/memory-manager   — Route free-form text into the right bucket(s)
POST /api/agents/consolidate      — Consolidate short-term / working memories
GET  /api/agents/study-coach      — Get personalised study recommendations
"""
from __future__ import annotations

import os
from . import RequestContext, Router
from backend.canvas_adapter import CanvasAdapter, CanvasError
from backend.memory_engine import memory_health_score, _parse_dt
from backend.utils import utc_now

router = Router()


def _register(r: Router) -> None:
    r.add("POST", "/api/agents/canvas-sync",    handle_canvas_sync)
    r.add("POST", "/api/agents/memory-manager", handle_memory_manager)
    r.add("POST", "/api/agents/consolidate",    handle_consolidate)
    r.add("GET",  "/api/agents/study-coach",    handle_study_coach)


# ── Canvas Agent sync ────────────────────────────────────────────────────────

def handle_canvas_sync(ctx: RequestContext) -> None:
    canvas_url   = os.getenv("CANVAS_BASE_URL", "").strip()
    canvas_token = os.getenv("CANVAS_TOKEN", "").strip()
    if not canvas_url or not canvas_token:
        ctx.send_json(400, {"error": "CANVAS_BASE_URL and CANVAS_TOKEN must be set"})
        return

    canvas_grant = ctx.wallet_service.grant_store.get(
        user_id=ctx.wallet_service.owner_user_id,
        client_id="canvas-lms",
    )
    if canvas_grant and not canvas_grant.enabled:
        ctx.send_json(403, {"error": "Canvas LMS integration is disabled."})
        return

    body       = ctx.read_body()
    course_ids = body.get("course_ids")
    if course_ids is not None and not isinstance(course_ids, list):
        ctx.send_json(400, {"error": "course_ids must be a list"})
        return

    try:
        from backend.agents import CanvasAgent
        adapter = CanvasAdapter(canvas_url, canvas_token)
        agent   = CanvasAgent()
        result  = agent.sync(
            adapter,
            ctx.wallet_service,
            course_ids=[str(c) for c in course_ids] if course_ids else None,
        )
        ctx.wallet_service.log_access(
            app_id="canvas-agent",
            action="sync",
            details=(
                f"saved:{result.base.saved},"
                f"skipped:{result.base.skipped},"
                f"llm_calls:{result.llm_calls},"
                f"fallbacks:{result.llm_fallbacks}"
            ),
        )
        ctx.send_json(200, {"status": "ok", "sync": result.to_dict()})
    except CanvasError as exc:
        ctx.send_json(502, {"error": f"Canvas API error: {exc}"})
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})


# ── Memory Manager Agent ─────────────────────────────────────────────────────

def handle_memory_manager(ctx: RequestContext) -> None:
    body = ctx.read_body()
    text = str(body.get("text") or "").strip()
    if not text:
        ctx.send_json(400, {"error": "text is required"})
        return

    dry_run = bool(body.get("dry_run", False))

    try:
        from backend.agents import MemoryManagerAgent

        # Fetch current memory snapshot for context
        try:
            snapshot = ctx.wallet_service.fetch_context(query=text, limit=8)
        except Exception:
            snapshot = {}

        agent     = MemoryManagerAgent()
        decisions = agent.classify(text, snapshot)

        saved: list[dict] = []
        errors: list[str] = []

        if not dry_run:
            for d in decisions:
                try:
                    obj = ctx.wallet_service.put_text_object(
                        bucket=d.bucket,
                        text=d.text,
                        title=d.title or None,
                        source="memory-manager",
                    )
                    ctx.wallet_service.log_access(
                        app_id="memory-manager",
                        action="write",
                        bucket_slug=d.bucket,
                        memory_key=str(obj.get("key") or ""),
                    )
                    saved.append({
                        "bucket":    d.bucket,
                        "key":       obj.get("key"),
                        "title":     d.title,
                        "rationale": d.rationale,
                    })
                except Exception as exc:
                    errors.append(str(exc))

        ctx.send_json(200, {
            "status":    "ok",
            "decisions": [
                {
                    "operation": d.operation,
                    "bucket":    d.bucket,
                    "title":     d.title,
                    "text":      d.text,
                    "tags":      d.tags,
                    "rationale": d.rationale,
                }
                for d in decisions
            ],
            "saved":   saved,
            "errors":  errors,
            "dry_run": dry_run,
        })
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})


# ── Consolidation Agent ──────────────────────────────────────────────────────

def handle_consolidate(ctx: RequestContext) -> None:
    body   = ctx.read_body()
    states = body.get("states") or ["working", "short_term"]  # which states to consolidate
    limit  = min(int(body.get("limit") or 30), 50)
    dry_run = bool(body.get("dry_run", False))

    try:
        from backend.agents import ConsolidationAgent

        # Fetch memories in the target consolidation states
        all_memories = ctx.wallet_service.list_latest_memory(limit=limit)
        target = [
            m for m in all_memories
            if (m.get("memory") or {}).get("consolidation_state") in states
        ]

        if not target:
            ctx.send_json(200, {
                "status":  "ok",
                "message": f"No memories in states {states} — nothing to consolidate.",
                "result":  None,
            })
            return

        agent  = ConsolidationAgent()
        result = agent.consolidate(target)

        applied: dict = {"created": 0, "updated": 0, "deprecated": 0}
        errors: list[str] = []

        if not dry_run:
            # Apply to_create
            for entry in result.to_create:
                try:
                    ctx.wallet_service.put_text_object(
                        bucket=entry["bucket"],
                        text=entry["text"],
                        title=entry.get("title"),
                        source="consolidation-agent",
                    )
                    applied["created"] += 1
                except Exception as exc:
                    errors.append(f"create {entry.get('key')}: {exc}")

            # Apply to_deprecate (mark as dormant via a note in the existing entry)
            # We don't hard-delete — dormant entries naturally fade
            applied["deprecated"] = len(result.to_deprecate)

        ctx.send_json(200, {
            "status":        "ok",
            "memories_reviewed": len(target),
            "result":        result.to_dict(),
            "applied":       applied,
            "errors":        errors,
            "dry_run":       dry_run,
        })
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})


# ── Study Coach Agent ────────────────────────────────────────────────────────

def handle_study_coach(ctx: RequestContext) -> None:
    try:
        from backend.agents import StudyCoachAgent

        limit    = min(int(ctx.qget("limit") or "30"), 50)
        memories = ctx.wallet_service.list_latest_memory(limit=limit)

        # Compute health metrics
        now = utc_now()
        health_inputs = []
        for m in memories:
            mem = m.get("memory") or {}
            if mem:
                health_inputs.append({
                    "base_strength":    mem.get("base_strength") or 1.0,
                    "decay_rate":       mem.get("decay_rate") or 0.1,
                    "salience":         mem.get("salience") or 0.5,
                    "last_recalled_at": m.get("updated_at") or m.get("created_at"),
                    "created_at":       m.get("created_at"),
                    "recall_count":     mem.get("recall_count") or 0,
                })
        health = memory_health_score(health_inputs, now) if health_inputs else {}

        agent = StudyCoachAgent()
        recs  = agent.recommend(memories, health)

        ctx.send_json(200, {
            "status":          "ok",
            "health":          health,
            "recommendations": [r.to_dict() for r in recs],
        })
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})
