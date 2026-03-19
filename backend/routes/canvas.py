from __future__ import annotations

import os
from . import RequestContext, Router
from backend.canvas_adapter import CanvasAdapter, CanvasError

router = Router()


def _register(r: Router) -> None:
    r.add("GET",  "/api/integrations/canvas/courses", handle_courses)
    r.add("POST", "/api/integrations/canvas/sync",    handle_sync)
    r.add("POST", "/api/agents/canvas-sync",          handle_sync)  # alias


def _get_canvas_adapter() -> CanvasAdapter:
    canvas_url   = os.getenv("CANVAS_BASE_URL", "").strip()
    canvas_token = os.getenv("CANVAS_TOKEN", "").strip()
    if not canvas_url or not canvas_token:
        raise RuntimeError("CANVAS_BASE_URL and CANVAS_TOKEN must be set in environment")
    return CanvasAdapter(canvas_url, canvas_token)


def handle_courses(ctx: RequestContext) -> None:
    try:
        adapter = _get_canvas_adapter()
        courses = adapter.get_courses()
        ctx.send_json(200, {
            "courses": [
                {
                    "id":             str(c.get("id", "")),
                    "name":           c.get("name") or c.get("course_code", ""),
                    "course_code":    c.get("course_code", ""),
                    "workflow_state": c.get("workflow_state", ""),
                }
                for c in courses
            ]
        })
    except RuntimeError as exc:
        ctx.send_json(400, {"error": str(exc)})
    except CanvasError as exc:
        ctx.send_json(502, {"error": f"Canvas API error: {exc}"})


def handle_sync(ctx: RequestContext) -> None:
    try:
        adapter = _get_canvas_adapter()
    except RuntimeError as exc:
        ctx.send_json(400, {"error": str(exc)})
        return

    # Block sync if the canvas-lms integration is disabled
    canvas_grant = ctx.grant_store.get(
        user_id=ctx.owner_user_id,
        client_id="canvas-lms",
    )
    if canvas_grant and not canvas_grant.enabled:
        ctx.send_json(403, {"error": "Canvas LMS integration is disabled. Enable it in Connected Apps to sync."})
        return

    body = ctx.read_body()
    course_ids = body.get("course_ids")
    if course_ids is not None and not isinstance(course_ids, list):
        ctx.send_json(400, {"error": "course_ids must be a list of strings"})
        return

    try:
        from backend.agents import LMSAgent
        agent  = LMSAgent()
        result = agent.sync(
            adapter,
            ctx.memory_service,
            course_ids=[str(c) for c in course_ids] if course_ids else None,
        )
        # Record access
        ctx.grant_store.record_memory_access(
            user_id=ctx.owner_user_id,
            client_id="canvas-lms",
        )
        ctx.memory_service.store.log_access(
            learner_id=ctx.memory_service.learner_id,
            app_id="canvas-agent",
            action="sync",
            details=(
                f"saved:{result.saved},"
                f"skipped:{result.skipped},"
                f"courses:{len(result.course_ids)}"
            ),
        )
        ctx.send_json(200, {"status": "ok", "sync": result.to_dict()})
    except CanvasError as exc:
        ctx.send_json(502, {"error": f"Canvas API error: {exc}"})
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})
