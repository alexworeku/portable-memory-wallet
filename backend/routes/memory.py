from __future__ import annotations

from . import RequestContext, Router

router = Router()


def _register(r: Router) -> None:
    r.add("GET",    "/api/memory/records",              handle_list)
    r.add("POST",   "/api/memory/records",              handle_create)
    r.add("GET",    "/api/memory/records/{id}",         handle_get)
    r.add("PUT",    "/api/memory/records/{id}",         handle_update)
    r.add("DELETE", "/api/memory/records/{id}",         handle_delete)
    r.add("POST",   "/api/memory/records/{id}/verify",  handle_verify)
    r.add("GET",    "/api/memory/search",               handle_search)
    r.add("GET",    "/api/memory/gaps",                 handle_gaps)
    r.add("GET",    "/api/memory/deadlines",            handle_deadlines)


def handle_list(ctx: RequestContext) -> None:
    domain      = ctx.qget("domain") or None
    schema_type = ctx.qget("schema_type") or None
    try:
        limit  = int(ctx.qget("limit", "50"))
        offset = int(ctx.qget("offset", "0"))
    except ValueError:
        ctx.send_json(400, {"error": "limit and offset must be integers"})
        return
    records = ctx.memory_service.list_records(
        domain=domain,
        schema_type=schema_type,
        limit=limit,
        offset=offset,
    )
    ctx.send_json(200, {"count": len(records), "records": records})


def handle_create(ctx: RequestContext) -> None:
    body = ctx.read_body()
    domain      = str(body.get("domain", "")).strip()
    schema_type = str(body.get("schema_type", "")).strip()
    title       = str(body.get("title", "")).strip()
    if not domain or not schema_type or not title:
        ctx.send_json(400, {"error": "domain, schema_type, and title are required"})
        return
    try:
        record = ctx.memory_service.create_record(
            domain=domain,
            schema_type=schema_type,
            source=str(body.get("source", "manual")),
            source_id=body.get("source_id") or None,
            title=title,
            structured=body.get("structured") if isinstance(body.get("structured"), dict) else {},
            summary=str(body.get("summary", "")),
            tags=[str(t) for t in (body.get("tags") or []) if t],
            confidence=float(body.get("confidence", 0.8)),
            verified_by_student=bool(body.get("verified_by_student", False)),
            valid_until=body.get("valid_until") or None,
        )
        ctx.send_json(200, {"record": record, "status": "created"})
    except (ValueError, Exception) as exc:
        ctx.send_json(400, {"error": str(exc)})


def handle_get(ctx: RequestContext) -> None:
    record_id = ctx.path_params.get("id", "")
    record = ctx.memory_service.get_record(record_id=record_id)
    if record is None:
        ctx.send_json(404, {"error": "Record not found"})
        return
    ctx.send_json(200, {"record": record})


def handle_update(ctx: RequestContext) -> None:
    record_id = ctx.path_params.get("id", "")
    body = ctx.read_body()
    # Allow updating any of these fields
    allowed = {"domain", "schema_type", "title", "structured", "summary", "tags",
               "confidence", "verified_by_student", "valid_until", "source"}
    fields = {k: v for k, v in body.items() if k in allowed}
    if not fields:
        ctx.send_json(400, {"error": "No updatable fields provided"})
        return
    try:
        record = ctx.memory_service.update_record(record_id=record_id, **fields)
        ctx.send_json(200, {"record": record, "status": "updated"})
    except Exception as exc:
        ctx.send_json(400, {"error": str(exc)})


def handle_delete(ctx: RequestContext) -> None:
    record_id = ctx.path_params.get("id", "")
    deleted = ctx.memory_service.delete_record(record_id=record_id)
    ctx.send_json(200, {"deleted": deleted, "id": record_id})


def handle_verify(ctx: RequestContext) -> None:
    record_id = ctx.path_params.get("id", "")
    try:
        record = ctx.memory_service.verify_record(record_id=record_id)
        ctx.send_json(200, {"record": record, "status": "verified"})
    except Exception as exc:
        ctx.send_json(400, {"error": str(exc)})


def handle_search(ctx: RequestContext) -> None:
    query  = ctx.qget("q", "").strip()
    domain = ctx.qget("domain") or None
    if not query:
        ctx.send_json(400, {"error": "q query parameter is required"})
        return
    try:
        limit = int(ctx.qget("limit", "20"))
    except ValueError:
        limit = 20
    records = ctx.memory_service.search(query=query, domain=domain, limit=limit)
    ctx.send_json(200, {"count": len(records), "records": records})


def handle_gaps(ctx: RequestContext) -> None:
    course_id = ctx.qget("course_id") or None
    resolved_str = ctx.qget("resolved", "false").lower()
    resolved = resolved_str in ("true", "1", "yes")
    records = ctx.memory_service.get_knowledge_gaps(course_id=course_id, resolved=resolved)
    ctx.send_json(200, {"count": len(records), "records": records})


def handle_deadlines(ctx: RequestContext) -> None:
    try:
        days = int(ctx.qget("days", "14"))
    except ValueError:
        days = 14
    records = ctx.memory_service.get_upcoming_deadlines(days=days)
    ctx.send_json(200, {"count": len(records), "records": records})
