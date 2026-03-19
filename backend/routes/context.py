from __future__ import annotations

from . import RequestContext, Router

router = Router()


def _register(r: Router) -> None:
    r.add("GET", "/api/context/study",  handle_study)
    r.add("GET", "/api/context/career", handle_career)
    r.add("GET", "/api/context/full",   handle_full)


def handle_study(ctx: RequestContext) -> None:
    course_id = ctx.qget("course_id") or None
    topic     = ctx.qget("topic") or None
    try:
        result = ctx.context_service.get_study_context(
            course_id=course_id,
            topic=topic,
        )
        ctx.send_json(200, result)
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})


def handle_career(ctx: RequestContext) -> None:
    try:
        result = ctx.context_service.get_career_context()
        ctx.send_json(200, result)
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})


def handle_full(ctx: RequestContext) -> None:
    try:
        result = ctx.context_service.get_full_context()
        ctx.send_json(200, result)
    except Exception as exc:
        ctx.send_json(500, {"error": str(exc)})
