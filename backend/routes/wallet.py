from __future__ import annotations
from . import RequestContext, Router

router = Router()


def _register(r: Router) -> None:
    r.add("GET",    "/api/health",                              handle_health)
    r.add("GET",    "/api/wallet/overview",                     handle_overview)
    r.add("GET",    "/api/wallet/latest",                       handle_latest)
    r.add("GET",    "/api/wallet/buckets/{bucket}/objects",     handle_bucket_objects)
    r.add("GET",    "/api/wallet/object",                       handle_get_object)
    r.add("GET",    "/api/wallet/apps",                         handle_list_apps)
    r.add("GET",    "/api/wallet/apps/{app_id}/memories",       handle_app_memories)
    r.add("GET",    "/api/wallet/apps/{app_id}/access-log",    handle_app_access_log)
    r.add("GET",    "/api/wallet/apps/{app_id}",                handle_get_app)
    # Human memory model endpoints
    r.add("GET",    "/api/wallet/memory/health",                handle_memory_health)
    r.add("GET",    "/api/wallet/memory/at-risk",               handle_memory_at_risk)
    r.add("GET",    "/api/wallet/memory/dormant",               handle_memory_dormant)
    r.add("GET",    "/api/wallet/memory/state",                 handle_memory_by_state)
    r.add("POST",   "/api/wallet/object",                       handle_post_object)
    r.add("POST",   "/api/wallet/buckets",                      handle_post_bucket)
    r.add("POST",   "/api/wallet/context",                      handle_context)
    r.add("POST",   "/api/wallet/search",                       handle_search)
    r.add("POST",   "/api/wallet/nl",                           handle_nl)
    r.add("POST",   "/api/wallet/memory/recall",                handle_memory_recall)
    r.add("PUT",    "/api/wallet/object",                       handle_put_object)
    r.add("PATCH",  "/api/wallet/apps/{app_id}",                handle_patch_app)
    r.add("DELETE", "/api/wallet/object",                       handle_delete_object)
    r.add("DELETE", "/api/wallet/apps/{app_id}",                handle_delete_app)
    r.add("DELETE", "/api/wallet/buckets/{bucket}",             handle_delete_bucket)


def handle_health(ctx: RequestContext) -> None:
    ctx.send_json(200, {"status": "ok", "service": "pmw_wallet"})


def handle_overview(ctx: RequestContext) -> None:
    buckets = ctx.wallet_service.list_buckets()
    total = sum(int(b.get("item_count") or 0) for b in buckets)
    latest = ctx.wallet_service.list_latest_memory(limit=12)
    ctx.send_json(200, {
        "buckets": buckets,
        "total_objects": total,
        "connected_apps": len(ctx.wallet_service.connected_apps()),
        "latest_memory": latest,
    })


def handle_latest(ctx: RequestContext) -> None:
    bucket = ctx.qget("bucket") or None
    limit = int(ctx.qget("limit", "20"))
    items = ctx.wallet_service.list_latest_memory(bucket=bucket, limit=limit)
    ctx.send_json(200, {"count": len(items), "items": items})


def handle_bucket_objects(ctx: RequestContext) -> None:
    bucket = ctx.path_params["bucket"]
    prefix = ctx.qget("prefix") or None
    objects = ctx.wallet_service.list_objects(bucket=bucket, prefix=prefix)
    ctx.send_json(200, {"bucket": bucket, "count": len(objects), "objects": objects})


def handle_get_object(ctx: RequestContext) -> None:
    bucket = ctx.qget("bucket")
    key = ctx.qget("key")
    if not bucket or not key:
        ctx.send_json(400, {"error": "bucket and key are required"})
        return
    obj = ctx.wallet_service.get_object(bucket=bucket, key=key)
    ctx.send_json(200, {"object": obj})


def handle_list_apps(ctx: RequestContext) -> None:
    ctx.send_json(200, {"apps": ctx.wallet_service.connected_apps()})


def handle_app_memories(ctx: RequestContext) -> None:
    app_id = ctx.path_params["app_id"]
    limit = int(ctx.qget("limit", "40"))
    query = ctx.qget("query") or None
    items = ctx.wallet_service.app_memories(app_id=app_id, limit=limit, query=query)
    ctx.wallet_service.log_access(
        app_id=app_id,
        action="list_memories",
        details=f"count:{len(items)}",
    )
    ctx.send_json(200, {"app_id": app_id, "count": len(items), "items": items})


def handle_app_access_log(ctx: RequestContext) -> None:
    app_id = ctx.path_params["app_id"]
    limit = int(ctx.qget("limit", "50"))
    entries = ctx.wallet_service.get_access_log(app_id=app_id, limit=limit)
    ctx.send_json(200, {"app_id": app_id, "count": len(entries), "entries": entries})


def handle_get_app(ctx: RequestContext) -> None:
    app_id = ctx.path_params["app_id"]
    app = ctx.wallet_service.connected_app(app_id=app_id)
    if app is None:
        ctx.send_json(404, {"error": "app not found"})
        return
    ctx.send_json(200, {"app": app})


def handle_post_object(ctx: RequestContext) -> None:
    body = ctx.read_body()
    bucket = str(body.get("bucket") or "").strip()
    text = str(body.get("text") or "").strip()
    key = str(body.get("key") or "").strip() or None
    title = str(body.get("title") or "").strip() or None
    tags = body.get("tags") if isinstance(body.get("tags"), list) else []
    attributes = body.get("attributes") if isinstance(body.get("attributes"), dict) else {}
    obj = ctx.wallet_service.put_text_object(
        bucket=bucket, key=key, text=text, title=title,
        tags=[str(t) for t in tags], attributes=attributes,
    )
    ctx.send_json(200, {"object": obj, "status": "saved"})


def handle_post_bucket(ctx: RequestContext) -> None:
    body = ctx.read_body()
    name = str(body.get("name") or "").strip()
    description = str(body.get("description") or "").strip()
    slug = str(body.get("slug") or "").strip() or None
    bucket = ctx.wallet_service.create_bucket(name=name, description=description, slug=slug)
    ctx.send_json(200, {"bucket": bucket, "status": "created"})


def handle_context(ctx: RequestContext) -> None:
    body = ctx.read_body()
    query = str(body.get("query") or "").strip()
    if not query:
        ctx.send_json(400, {"error": "query is required"})
        return
    limit = min(int(body.get("limit") or 8), 20)
    ctx.send_json(200, ctx.wallet_service.fetch_context(query=query, limit=limit))


def handle_search(ctx: RequestContext) -> None:
    body = ctx.read_body()
    query = str(body.get("query") or "").strip()
    buckets = body.get("buckets") if isinstance(body.get("buckets"), list) else None
    limit = int(body.get("limit") or 10)
    result = ctx.wallet_service.semantic_search(
        query=query,
        buckets=[str(b) for b in buckets] if buckets else None,
        limit=limit,
    )
    ctx.send_json(200, result)


def handle_nl(ctx: RequestContext) -> None:
    body = ctx.read_body()
    command = str(body.get("command") or "").strip()
    ctx.send_json(200, ctx.wallet_service.execute_nl_command(command=command))


def handle_put_object(ctx: RequestContext) -> None:
    body = ctx.read_body()
    bucket = str(body.get("bucket") or "").strip()
    key = str(body.get("key") or "").strip()
    text = str(body.get("text") or "").strip()
    title = str(body.get("title") or "").strip() or None
    tags = body.get("tags") if isinstance(body.get("tags"), list) else []
    attributes = body.get("attributes") if isinstance(body.get("attributes"), dict) else {}
    if not key:
        ctx.send_json(400, {"error": "key is required for updates"})
        return
    obj = ctx.wallet_service.put_text_object(
        bucket=bucket, key=key, text=text, title=title,
        tags=[str(t) for t in tags], attributes=attributes,
    )
    ctx.send_json(200, {"object": obj, "status": "updated"})


def handle_patch_app(ctx: RequestContext) -> None:
    app_id = ctx.path_params["app_id"]
    body = ctx.read_body()
    access = body.get("access")
    if access is not None and not isinstance(access, dict):
        ctx.send_json(400, {"error": "access must be an object"})
        return
    cedar_permissions = body.get("cedar_permissions")
    if cedar_permissions is not None and not isinstance(cedar_permissions, dict):
        ctx.send_json(400, {"error": "cedar_permissions must be an object"})
        return
    enabled = bool(body["enabled"]) if "enabled" in body else None
    duration_days = int(body["access_duration_days"]) if "access_duration_days" in body else None
    access_expires_at = str(body["access_expires_at"]).strip() if body.get("access_expires_at") else None
    updated = ctx.wallet_service.update_app_access(
        app_id=app_id,
        access=access if isinstance(access, dict) else None,
        enabled=enabled,
        cedar_permissions=cedar_permissions if isinstance(cedar_permissions, dict) else None,
        access_duration_days=duration_days,
        access_expires_at=access_expires_at,
    )
    if not updated:
        ctx.send_json(404, {"error": "app not found"})
        return
    ctx.send_json(200, {"app": updated})


def handle_delete_object(ctx: RequestContext) -> None:
    bucket = ctx.qget("bucket")
    key = ctx.qget("key")
    if not bucket or not key:
        ctx.send_json(400, {"error": "bucket and key are required"})
        return
    deleted = ctx.wallet_service.delete_object(bucket=bucket, key=key)
    ctx.send_json(200, {"deleted": deleted, "bucket": bucket, "key": key})


def handle_delete_app(ctx: RequestContext) -> None:
    app_id = ctx.path_params["app_id"]
    revoked = ctx.wallet_service.revoke_app(app_id=app_id)
    ctx.send_json(200, {"revoked": revoked, "app_id": app_id})


def handle_delete_bucket(ctx: RequestContext) -> None:
    bucket = ctx.path_params["bucket"].strip("/")
    body = ctx.read_body()
    confirmation_text = str(body.get("confirm_text") or "").strip()
    deleted = ctx.wallet_service.delete_bucket(bucket=bucket, confirmation_text=confirmation_text)
    ctx.send_json(200, {"deleted": deleted, "bucket": bucket})


# ── Human memory model endpoints ─────────────────────────────────────────────

def handle_memory_health(ctx: RequestContext) -> None:
    """Return aggregate memory health: overall score, per-bucket breakdown, at-risk counts."""
    health = ctx.wallet_service.get_memory_health()
    ctx.send_json(200, health)


def handle_memory_at_risk(ctx: RequestContext) -> None:
    """Return memories approaching the dormant threshold — candidates for review/reinforcement."""
    limit = int(ctx.qget("limit", "20"))
    items = ctx.wallet_service.get_at_risk_memories(limit=limit)
    ctx.send_json(200, {"count": len(items), "items": items})


def handle_memory_dormant(ctx: RequestContext) -> None:
    """Return memories that have effectively been forgotten (strength below dormant threshold)."""
    limit = int(ctx.qget("limit", "20"))
    items = ctx.wallet_service.get_dormant_memories(limit=limit)
    ctx.send_json(200, {"count": len(items), "items": items})


def handle_memory_by_state(ctx: RequestContext) -> None:
    state = ctx.qget("state") or "long_term"
    valid = {"working", "short_term", "long_term", "dormant"}
    if state not in valid:
        ctx.send_json(400, {"error": f"state must be one of: {', '.join(sorted(valid))}"})
        return
    limit = int(ctx.qget("limit", "100"))
    items = ctx.wallet_service.list_by_consolidation_state(state=state, limit=limit)
    ctx.send_json(200, {"state": state, "count": len(items), "items": items})


def handle_memory_recall(ctx: RequestContext) -> None:
    """
    Record a recall event for a memory, strengthening it via spaced repetition.
    Body: { bucket, key }
    """
    body = ctx.read_body()
    bucket = str(body.get("bucket") or "").strip()
    key = str(body.get("key") or "").strip()
    if not bucket or not key:
        ctx.send_json(400, {"error": "bucket and key are required"})
        return
    obj = ctx.wallet_service.recall_object(bucket=bucket, key=key)
    ctx.send_json(200, {"object": obj, "status": "reinforced"})
