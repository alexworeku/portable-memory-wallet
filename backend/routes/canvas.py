from __future__ import annotations
import os
from . import RequestContext, Router
from backend.canvas_adapter import CanvasAdapter, CanvasError
from backend.canvas_pipeline import CanvasPipeline

router = Router()


def _register(r: Router) -> None:
    r.add("GET",  "/api/integrations/canvas/courses", handle_courses)
    r.add("POST", "/api/integrations/canvas/sync",    handle_sync)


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
                    "id": str(c.get("id", "")),
                    "name": c.get("name") or c.get("course_code", ""),
                    "course_code": c.get("course_code", ""),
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
    canvas_grant = ctx.wallet_service.grant_store.get(
        user_id=ctx.wallet_service.owner_user_id,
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
    use_agent = ctx.qget("agent", "false").lower() in ("true", "1", "yes")

    try:
        if use_agent:
            from backend.agents import CanvasAgent
            agent  = CanvasAgent()
            result = agent.sync(
                adapter,
                ctx.wallet_service,
                course_ids=[str(c) for c in course_ids] if course_ids else None,
            )
            ctx.wallet_service.grant_store.record_memory_access(
                user_id=ctx.wallet_service.owner_user_id,
                client_id="canvas-lms",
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
            ctx.send_json(200, {"status": "ok", "mode": "agent", "sync": result.to_dict()})
        else:
            pipeline = CanvasPipeline(adapter, ctx.wallet_service)
            result   = pipeline.sync(course_ids=[str(c) for c in course_ids] if course_ids else None)
            ctx.wallet_service.grant_store.record_memory_access(
                user_id=ctx.wallet_service.owner_user_id,
                client_id="canvas-lms",
            )
            ctx.wallet_service.log_access(
                app_id="canvas-lms",
                action="sync",
                details=f"saved:{result.saved},skipped:{result.skipped},errors:{len(result.errors)}",
            )
            ctx.send_json(200, {"status": "ok", "mode": "rules", "sync": result.to_dict()})
    except CanvasError as exc:
        ctx.send_json(502, {"error": f"Canvas API error: {exc}"})
