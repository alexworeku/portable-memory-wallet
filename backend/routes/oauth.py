from __future__ import annotations
from urllib.parse import urlencode
from . import RequestContext, Router

router = Router()


def _register(r: Router) -> None:
    r.add("GET",  "/.well-known/oauth-authorization-server", handle_metadata)
    r.add("POST", "/oauth/authorize",                        handle_authorize)
    r.add("POST", "/oauth/token",                            handle_token)


def handle_metadata(ctx: RequestContext) -> None:
    base = ctx.base_url()
    ctx.send_json(200, {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": ["mcp:memory:read", "mcp:memory:write"],
        "token_endpoint_auth_methods_supported": ["none"],
    })


def handle_authorize(ctx: RequestContext) -> None:
    body = ctx.read_body()
    client_id      = str(body.get("client_id") or "").strip()
    redirect_uri   = str(body.get("redirect_uri") or "").strip()
    code_challenge = str(body.get("code_challenge") or "").strip()
    scopes         = [str(s) for s in body.get("scopes") or []]
    cedar_perms    = body.get("cedar_permissions")
    state          = str(body.get("state") or "").strip()
    if not client_id or not redirect_uri or not code_challenge:
        ctx.send_json(400, {"error": "client_id, redirect_uri, and code_challenge are required"})
        return
    if not isinstance(cedar_perms, dict):
        ctx.send_json(400, {"error": "cedar_permissions must be an object"})
        return
    code = ctx.oauth_store.create_auth_code(
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        scopes=scopes,
        cedar_permissions=cedar_perms,
    )
    qs = {"code": code}
    if state:
        qs["state"] = state
    redirect_to = redirect_uri + ("&" if "?" in redirect_uri else "?") + urlencode(qs)
    ctx.send_json(200, {"redirect_to": redirect_to})


def handle_token(ctx: RequestContext) -> None:
    body = ctx.read_body()
    grant_type    = str(body.get("grant_type") or "")
    code          = str(body.get("code") or "").strip()
    client_id     = str(body.get("client_id") or "").strip()
    redirect_uri  = str(body.get("redirect_uri") or "").strip()
    code_verifier = str(body.get("code_verifier") or "").strip()
    if grant_type != "authorization_code":
        ctx.send_json(400, {"error": "unsupported_grant_type"})
        return
    if not code or not client_id or not redirect_uri or not code_verifier:
        ctx.send_json(400, {"error": "code, client_id, redirect_uri, and code_verifier are required"})
        return
    auth_code = ctx.oauth_store.exchange_code(
        code=code, client_id=client_id,
        redirect_uri=redirect_uri, code_verifier=code_verifier,
    )
    if auth_code is None:
        ctx.send_json(400, {"error": "invalid_grant"})
        return
    user_id = ctx.wallet_service.owner_user_id
    access_token = ctx.oauth_store.create_access_token(
        client_id=client_id,
        user_id=user_id,
        scopes=auth_code.scopes,
        cedar_permissions=auth_code.cedar_permissions,
    )
    ctx.wallet_service.grant_store.upsert(user_id=user_id, client_id=client_id, scopes=auth_code.scopes)
    ctx.wallet_service.grant_store.update_management(
        user_id=user_id, client_id=client_id,
        cedar_permissions=auth_code.cedar_permissions,
    )
    ctx.send_json(200, {
        "access_token": access_token.token,
        "token_type": "Bearer",
        "expires_in": 30 * 86400,
        "scope": " ".join(access_token.scopes),
    })
