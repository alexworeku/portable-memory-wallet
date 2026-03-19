from __future__ import annotations

from . import RequestContext, Router
from backend.grant_store import (
    normalize_access_profile,
    normalize_cedar_permissions,
)
from backend.utils import utc_now_iso

router = Router()


def _register(r: Router) -> None:
    r.add("GET",    "/api/health",              handle_health)
    r.add("GET",    "/api/wallet/apps",         handle_list_apps)
    r.add("GET",    "/api/wallet/apps/{id}",    handle_get_app)
    r.add("PATCH",  "/api/wallet/apps/{id}",    handle_patch_app)
    r.add("DELETE", "/api/wallet/apps/{id}",    handle_delete_app)


def handle_health(ctx: RequestContext) -> None:
    ctx.send_json(200, {"status": "ok", "service": "study-intelligence"})


def _grant_to_app(grant) -> dict:
    """Convert an IntegrationGrantRecord into the shape the frontend expects."""
    return {
        "app_id":                grant.client_id,
        "client_id":             grant.client_id,
        "grant_id":              grant.grant_id,
        "user_id":               grant.user_id,
        "scopes":                list(grant.scopes),
        "enabled":               grant.enabled,
        "app_access_profile":    grant.app_access_profile,
        "cedar_permissions":     grant.cedar_permissions,
        "last_memory_access_at": grant.last_memory_access_at,
        "access_expires_at":     grant.access_expires_at,
        "created_at":            grant.created_at,
        "updated_at":            grant.updated_at,
    }


def handle_list_apps(ctx: RequestContext) -> None:
    grants = ctx.grant_store.list(user_id=ctx.owner_user_id)
    apps = [_grant_to_app(g) for g in grants]
    ctx.send_json(200, {"apps": apps})


def handle_get_app(ctx: RequestContext) -> None:
    app_id = ctx.path_params.get("id", "")
    grant  = ctx.grant_store.get(user_id=ctx.owner_user_id, client_id=app_id)
    if grant is None:
        ctx.send_json(404, {"error": "App not found"})
        return
    ctx.send_json(200, {"app": _grant_to_app(grant)})


def handle_patch_app(ctx: RequestContext) -> None:
    app_id = ctx.path_params.get("id", "")
    body   = ctx.read_body()

    enabled           = bool(body["enabled"]) if "enabled" in body else None
    cedar_permissions = body.get("cedar_permissions")
    access_expires_at = str(body["access_expires_at"]).strip() if body.get("access_expires_at") else None

    if cedar_permissions is not None and not isinstance(cedar_permissions, dict):
        ctx.send_json(400, {"error": "cedar_permissions must be an object"})
        return

    record = ctx.grant_store.update_management(
        user_id=ctx.owner_user_id,
        client_id=app_id,
        enabled=enabled,
        access_expires_at=access_expires_at,
        cedar_permissions=cedar_permissions,
    )
    if record is None:
        ctx.send_json(404, {"error": "App not found"})
        return
    ctx.send_json(200, {"app": _grant_to_app(record)})


def handle_delete_app(ctx: RequestContext) -> None:
    app_id  = ctx.path_params.get("id", "")
    revoked = ctx.grant_store.revoke_by_client(
        user_id=ctx.owner_user_id,
        client_id=app_id,
    )
    ctx.send_json(200, {"revoked": revoked, "app_id": app_id})
