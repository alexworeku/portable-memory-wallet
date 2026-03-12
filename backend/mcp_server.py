"""
MCP server for the Learner Memory Wallet.

Runs as an HTTP/SSE server on port 8091 (default).
Every request must carry a valid Bearer token issued by the OAuth flow
at http://localhost:8090/oauth/authorize.

Run:
    python -m backend.mcp_server [--port 8091]

Register in Claude Desktop / any MCP client:
    {
      "mcpServers": {
        "learner-memory": {
          "url": "http://localhost:8091/sse",
          "headers": { "Authorization": "Bearer <your-token>" }
        }
      }
    }
"""
from __future__ import annotations

import argparse
import os
from contextvars import ContextVar
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from backend.cedar_auth import CedarAuthorizer, CedarPolicyRule
from backend.oauth_store import AccessToken, OAuthStore
from backend.runtime import build_wallet_service_from_env
from backend.utils import load_dotenv
from backend.wallet import PMWWalletService


# ---------------------------------------------------------------------------
# Per-request context — set by BearerAuthMiddleware on every request
# ---------------------------------------------------------------------------

_current_token: ContextVar[AccessToken | None] = ContextVar("_current_token", default=None)


# ---------------------------------------------------------------------------
# Authorization helpers
# ---------------------------------------------------------------------------

def _token() -> AccessToken:
    """Return the validated token for the current request, or raise."""
    token = _current_token.get()
    if token is None:
        raise PermissionError("No valid token for this request.")
    return token


def _require_scope(scope: str) -> None:
    """
    Assert the current token carries a required OAuth scope.
    Raises PermissionError with a clear message if not.

    Scopes:
        mcp:memory:read  — required for all read tools
        mcp:memory:write — required for all write tools
    """
    token = _token()
    if scope not in token.scopes:
        raise PermissionError(
            f"Access denied: this tool requires the '{scope}' scope, "
            f"which was not granted during authorization. "
            f"Granted scopes: {', '.join(token.scopes) or 'none'}."
        )


def _require_cedar(wallet: PMWWalletService, action: str, bucket: str) -> None:
    """
    Assert the current token's Cedar policy permits (action, bucket).
    Raises PermissionError with a clear message if not.

    This is a pre-flight check — the wallet's own Cedar authorizer also
    enforces this at execution time, but the explicit check here surfaces
    the denied permission to the LLM client before any DB work is done.
    """
    token = _token()
    bucket_perms = token.cedar_permissions.get(bucket, {})
    if not bucket_perms.get(action, False):
        raise PermissionError(
            f"Access denied: '{action}' on bucket '{bucket}' was not approved "
            f"by the user for client '{token.client_id}'. "
            f"Approved actions for '{bucket}': "
            f"{[a for a, v in bucket_perms.items() if v] or ['none']}."
        )


# ---------------------------------------------------------------------------
# Cedar authorizer factory from token permissions
# ---------------------------------------------------------------------------

def _build_cedar_authorizer(cedar_permissions: dict[str, dict[str, bool]], client_id: str) -> CedarAuthorizer:
    """Build a Cedar authorizer containing only the rules the user approved for this client."""
    rules: list[CedarPolicyRule] = []
    for bucket, actions in cedar_permissions.items():
        for action, allowed in actions.items():
            if allowed:
                rules.append(
                    CedarPolicyRule(
                        policy_id=f"grant_{client_id}_{action}_{bucket}",
                        effect="permit",
                        principal=client_id,
                        action=action,      # type: ignore[arg-type]
                        bucket=bucket,      # type: ignore[arg-type]
                    )
                )
    return CedarAuthorizer(rules)


def _scoped_wallet(token: AccessToken, base: PMWWalletService) -> PMWWalletService:
    """Return a wallet whose Cedar authorizer is limited to what this token was granted."""
    cedar = _build_cedar_authorizer(token.cedar_permissions, token.client_id)
    return PMWWalletService(
        learner_id=base.learner_id,
        owner_user_id=base.owner_user_id,
        principal=token.client_id,
        relational_store=base.relational_store,
        cedar_authorizer=cedar,
        grant_store=base.grant_store,
    )


# ---------------------------------------------------------------------------
# Auth middleware
# ---------------------------------------------------------------------------

class BearerAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, oauth_store: OAuthStore) -> None:
        super().__init__(app)
        self._oauth_store = oauth_store

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        if request.method == "OPTIONS" or request.url.path in {"/", "/health"}:
            return await call_next(request)

        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return JSONResponse(
                {
                    "error": "unauthorized",
                    "detail": "Bearer token required. Obtain a token via the OAuth flow at /oauth/authorize.",
                },
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="Learner Memory Wallet"'},
            )

        token_str = auth[7:].strip()
        token = self._oauth_store.validate_token(token_str)
        if token is None:
            return JSONResponse(
                {
                    "error": "unauthorized",
                    "detail": "Invalid or expired token.",
                },
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="Learner Memory Wallet"'},
            )

        _current_token.set(token)
        return await call_next(request)


# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------

_base_wallet: PMWWalletService | None = None


def _get_base_wallet() -> PMWWalletService:
    global _base_wallet
    if _base_wallet is None:
        _base_wallet, _ = build_wallet_service_from_env()
    return _base_wallet


def _wallet() -> PMWWalletService:
    """Cedar-scoped wallet for the current request — principal is the client_id."""
    return _scoped_wallet(_token(), _get_base_wallet())


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "Learner Memory Wallet",
    instructions=(
        "Tools for reading and writing learner context stored in the Portable Memory Wallet. "
        "Memory is organised into 8 typed buckets: profile, goals, progress, performance, "
        "knowledge_gaps, mastery, preferences, schedule. "
        "Each tool enforces two authorization layers: "
        "(1) OAuth scope — mcp:memory:read for read tools, mcp:memory:write for write tools; "
        "(2) Cedar per-bucket permissions — the user approved specific actions (List/Read/Write/Delete) "
        "per bucket during the OAuth consent step. "
        "Call fetch_learner_context or get_learner_snapshot first for cold-start context."
    ),
)


# ---------------------------------------------------------------------------
# Read tools  (require mcp:memory:read scope + Cedar GetObject/ListBucket)
# ---------------------------------------------------------------------------

@mcp.tool()
def fetch_learner_context(query: str, limit: int = 8) -> dict[str, Any]:
    """
    PRIMARY CONTEXT TOOL. Call this first before every learner-facing response.

    Returns:
    - snapshot: latest entry from profile, goals, and schedule (always included)
    - relevant_memories: top-N entries semantically matched to the query from all
      buckets the token has GetObject permission on

    Authorization: requires mcp:memory:read scope + GetObject on accessed buckets.

    Args:
        query: Current conversation text or topic to retrieve context for.
        limit: Max relevant memories beyond the snapshot (default 8, max 20).
    """
    _require_scope("mcp:memory:read")
    return _wallet().fetch_context(query=query, limit=min(limit, 20))


@mcp.tool()
def get_learner_snapshot() -> dict[str, Any]:
    """
    Zero-argument cold-start tool. Returns the most recent entry from every bucket
    the token has GetObject permission on. Use when there is no query to match against.

    Authorization: requires mcp:memory:read scope + GetObject on accessed buckets.
    """
    _require_scope("mcp:memory:read")
    wallet = _wallet()
    snapshot: dict[str, Any] = {}
    for bucket_info in wallet.list_buckets():
        bucket = bucket_info["memory_type"]
        if not bucket_info.get("access", {}).get("view"):
            continue
        rows = wallet.relational_store.list_latest_memories(
            learner_id=wallet.learner_id,
            bucket_slug=bucket,
            limit=1,
        )
        if rows:
            snapshot[bucket] = wallet._record_view(rows[0])
    return {
        "snapshot": snapshot,
        "accessible_buckets": len(snapshot),
        "total_buckets": len(wallet.list_buckets()),
    }


@mcp.tool()
def search_learner_memory(
    query: str,
    buckets: list[str] | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """
    Semantic search across learner memory buckets.

    Authorization: requires mcp:memory:read scope.
    Cedar: only searches buckets where ListBucket + GetObject were approved.

    Args:
        query: Search query text.
        buckets: Optional list of bucket slugs to restrict search.
                 Valid: profile, goals, progress, performance,
                        knowledge_gaps, mastery, preferences, schedule.
        limit: Max results (default 10, max 20).
    """
    _require_scope("mcp:memory:read")
    return _wallet().semantic_search(query=query, buckets=buckets, limit=min(limit, 20))


@mcp.tool()
def get_bucket_memories(bucket: str, limit: int = 20) -> dict[str, Any]:
    """
    Retrieve recent memory entries from a specific bucket.

    Authorization: requires mcp:memory:read scope + ListBucket and GetObject on
    the requested bucket, as approved during the OAuth consent step.

    Args:
        bucket: Bucket slug. One of: profile, goals, progress, performance,
                knowledge_gaps, mastery, preferences, schedule.
        limit: Max entries to return (default 20, max 100).
    """
    _require_scope("mcp:memory:read")
    _require_cedar(_wallet(), "ListBucket", bucket)
    _require_cedar(_wallet(), "GetObject", bucket)
    items = _wallet().list_objects(bucket=bucket)
    capped = items[:max(1, min(limit, 100))]
    return {"bucket": bucket, "count": len(capped), "items": capped}


@mcp.tool()
def list_memory_buckets() -> list[dict[str, Any]]:
    """
    List all learner memory buckets the current token has access to,
    with item counts and per-bucket access flags (view / save / remove).

    Authorization: requires mcp:memory:read scope. Buckets without ListBucket
    permission are automatically filtered out.
    """
    _require_scope("mcp:memory:read")
    return _wallet().list_buckets()


@mcp.tool()
def list_connected_apps() -> list[dict[str, Any]]:
    """
    List all apps connected to this Memory Wallet and their Cedar access profiles.
    Useful for understanding data provenance — which app wrote which memory.

    Authorization: requires mcp:memory:read scope.
    """
    _require_scope("mcp:memory:read")
    # Uses the base wallet (full access) since this reads grant metadata, not bucket data.
    return _get_base_wallet().connected_apps()


# ---------------------------------------------------------------------------
# Write tools  (require mcp:memory:write scope + Cedar PutObject/DeleteObject)
# ---------------------------------------------------------------------------

@mcp.tool()
def save_learner_memory(
    bucket: str,
    text: str,
    title: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """
    Save a new memory entry to a learner bucket.
    Use this to persist insights or facts discovered during an LLM interaction.

    Authorization: requires mcp:memory:write scope + PutObject on the target
    bucket, as approved during the OAuth consent step.

    Args:
        bucket: Target bucket slug.
        text: Memory content to save.
        title: Optional short label for this memory.
        tags: Optional list of tags.
    """
    _require_scope("mcp:memory:write")
    _require_cedar(_wallet(), "PutObject", bucket)
    return _wallet().put_text_object(bucket=bucket, text=text, title=title or None, tags=tags or [])


@mcp.tool()
def update_learner_memory(
    bucket: str,
    key: str,
    text: str,
    title: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """
    Update an existing memory entry by its key.

    Authorization: requires mcp:memory:write scope + PutObject on the bucket.

    Args:
        bucket: Bucket slug the entry lives in.
        key: The entry_id of the memory to update.
        text: New content text.
        title: Optional updated title.
        tags: Optional updated tags.
    """
    _require_scope("mcp:memory:write")
    _require_cedar(_wallet(), "PutObject", bucket)
    return _wallet().put_text_object(bucket=bucket, key=key, text=text, title=title or None, tags=tags or [])


@mcp.tool()
def bulk_save_memories(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Save multiple memory entries in a single call.
    Saves what it can — entries that fail permission checks are reported in 'errors'
    rather than aborting the entire batch.

    Authorization: requires mcp:memory:write scope. Each entry is individually
    Cedar-checked for PutObject on its target bucket.

    Args:
        entries: List of objects, each with:
                   bucket (str, required)
                   text   (str, required)
                   title  (str, optional)
                   tags   (list[str], optional)

    Example:
        [
          {"bucket": "knowledge_gaps", "text": "Struggles with chain rule", "title": "Calc gap"},
          {"bucket": "mastery",        "text": "Understands basic limits",  "title": "Limits OK"}
        ]
    """
    _require_scope("mcp:memory:write")
    wallet = _wallet()
    saved: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for i, entry in enumerate(entries):
        bucket = str(entry.get("bucket") or "").strip()
        text   = str(entry.get("text")   or "").strip()
        if not bucket or not text:
            errors.append({"index": i, "bucket": bucket, "error": "bucket and text are required"})
            continue
        # Per-entry Cedar pre-flight
        bucket_perms = _token().cedar_permissions.get(bucket, {})
        if not bucket_perms.get("PutObject", False):
            errors.append({
                "index": i,
                "bucket": bucket,
                "error": f"PutObject on '{bucket}' was not approved for this client.",
            })
            continue
        try:
            result = wallet.put_text_object(
                bucket=bucket,
                text=text,
                title=str(entry.get("title") or "").strip() or None,
                tags=[str(t) for t in entry.get("tags") or [] if str(t).strip()],
            )
            saved.append(result)
        except Exception as exc:
            errors.append({"index": i, "bucket": bucket, "error": str(exc)})

    return {
        "saved_count": len(saved),
        "error_count": len(errors),
        "saved": saved,
        "errors": errors,
    }


@mcp.tool()
def delete_learner_memory(bucket: str, key: str) -> dict[str, Any]:
    """
    Delete a memory entry from a bucket.

    Authorization: requires mcp:memory:write scope + DeleteObject on the bucket,
    as approved during the OAuth consent step.

    Args:
        bucket: Bucket slug the entry lives in.
        key: The entry_id of the memory to delete.
    """
    _require_scope("mcp:memory:write")
    _require_cedar(_wallet(), "DeleteObject", bucket)
    deleted = _wallet().delete_object(bucket=bucket, key=key)
    return {"deleted": deleted, "bucket": bucket, "key": key}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    load_dotenv(".env")
    parser = argparse.ArgumentParser(description="PMW MCP Server (HTTP/SSE)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args(argv)

    oauth_store_path = os.getenv("PMW_OAUTH_TOKEN_DB_PATH", "./oauth_tokens.json")
    oauth_store = OAuthStore(oauth_store_path)

    app = mcp.sse_app()
    app.add_middleware(BearerAuthMiddleware, oauth_store=oauth_store)

    print(f"PMW MCP server running at http://{args.host}:{args.port}/sse")
    print("Requires: Authorization: Bearer <token>")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
