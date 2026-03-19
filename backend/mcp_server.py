"""
MCP server for the Study Intelligence learner memory system.

Runs as an HTTP/SSE server on port 8091 (default).
Every request must carry a valid Bearer token issued by the OAuth flow
at http://localhost:8090/oauth/authorize.

Run:
    python -m backend.mcp_server [--port 8091]

Register in Claude Desktop / any MCP client:
    {
      "mcpServers": {
        "study-intelligence": {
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

from backend.oauth_store import AccessToken, OAuthStore
from backend.runtime import build_runtime_from_env, AppRuntime
from backend.utils import load_dotenv


# ---------------------------------------------------------------------------
# Per-request context
# ---------------------------------------------------------------------------

_current_token: ContextVar[AccessToken | None] = ContextVar("_current_token", default=None)


# ---------------------------------------------------------------------------
# Authorization helpers
# ---------------------------------------------------------------------------

def _token() -> AccessToken:
    token = _current_token.get()
    if token is None:
        raise PermissionError("No valid token for this request.")
    return token


def _require_scope(scope: str) -> None:
    token = _token()
    if scope not in token.scopes:
        raise PermissionError(
            f"Access denied: this tool requires the '{scope}' scope, "
            f"which was not granted during authorization. "
            f"Granted scopes: {', '.join(token.scopes) or 'none'}."
        )


# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------

_base_runtime: AppRuntime | None = None


def _get_runtime() -> AppRuntime:
    global _base_runtime
    if _base_runtime is None:
        _base_runtime = build_runtime_from_env()
    return _base_runtime


def _service():
    """Return the MemoryService for the current learner."""
    return _get_runtime().memory_service


def _context():
    """Return the ContextService."""
    return _get_runtime().context_service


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
                    "error":  "unauthorized",
                    "detail": "Bearer token required. Obtain a token via the OAuth flow at /oauth/authorize.",
                },
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="Study Intelligence"'},
            )

        token_str = auth[7:].strip()
        token = self._oauth_store.validate_token(token_str)
        if token is None:
            return JSONResponse(
                {
                    "error":  "unauthorized",
                    "detail": "Invalid or expired token.",
                },
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="Study Intelligence"'},
            )

        _current_token.set(token)
        return await call_next(request)


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "Study Intelligence Memory",
    instructions=(
        "Tools for reading and writing learner memory in the Study Intelligence system. "
        "Memory is organised into domains: academic, career, profile, goals, interactions. "
        "Each tool enforces OAuth scope checks: mcp:memory:read for read tools, "
        "mcp:memory:write for write tools. "
        "Call get_study_context first for cold-start academic context."
    ),
)


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------

@mcp.tool()
def get_study_context(course_id: str = "", topic: str = "") -> dict[str, Any]:
    """
    Get the learner's academic study context.
    Returns enrollments, knowledge gaps, upcoming deadlines, recent assessments, mastery.

    Authorization: requires mcp:memory:read scope.

    Args:
        course_id: Optional course ID to filter context for a specific course.
        topic: Optional topic keyword to filter gaps and mastery.
    """
    _require_scope("mcp:memory:read")
    return _context().get_study_context(
        course_id=course_id or None,
        topic=topic or None,
    )


@mcp.tool()
def get_career_context() -> dict[str, Any]:
    """
    Get the learner's career context: skills, interests, work experience, career goals.

    Authorization: requires mcp:memory:read scope.
    """
    _require_scope("mcp:memory:read")
    return _context().get_career_context()


@mcp.tool()
def get_student_profile() -> dict[str, Any]:
    """
    Get the learner's profile: identity, learning preferences, background.

    Authorization: requires mcp:memory:read scope.
    """
    _require_scope("mcp:memory:read")
    return _service().get_profile()


@mcp.tool()
def get_knowledge_gaps(course_id: str = "", resolved: bool = False) -> list[dict[str, Any]]:
    """
    Get active knowledge gaps for the learner.

    Authorization: requires mcp:memory:read scope.

    Args:
        course_id: Optional course ID to filter gaps.
        resolved:  If True, return resolved gaps instead of active ones.
    """
    _require_scope("mcp:memory:read")
    return _service().get_knowledge_gaps(
        course_id=course_id or None,
        resolved=resolved,
    )


@mcp.tool()
def get_upcoming_deadlines(days: int = 14) -> list[dict[str, Any]]:
    """
    Get upcoming assignment deadlines within the next N days.

    Authorization: requires mcp:memory:read scope.

    Args:
        days: Number of days to look ahead (default 14).
    """
    _require_scope("mcp:memory:read")
    return _service().get_upcoming_deadlines(days=days)


@mcp.tool()
def search_memory(query: str, domain: str = "") -> list[dict[str, Any]]:
    """
    Search the learner's memory by keyword.

    Authorization: requires mcp:memory:read scope.

    Args:
        query:  Search text.
        domain: Optional domain filter: academic, career, profile, goals, interactions.
    """
    _require_scope("mcp:memory:read")
    return _service().search(query=query, domain=domain or None, limit=20)


# ---------------------------------------------------------------------------
# Write tools
# ---------------------------------------------------------------------------

@mcp.tool()
def save_interaction(
    domain: str,
    schema_type: str,
    title: str,
    structured: dict[str, Any] | None = None,
    summary: str = "",
    tags: list[str] | None = None,
    confidence: float = 0.8,
) -> dict[str, Any]:
    """
    Save a new memory record.
    Use to persist facts, observations, or insights discovered during an interaction.

    Authorization: requires mcp:memory:write scope.

    Args:
        domain:      One of: academic, career, profile, goals, interactions.
        schema_type: Type within the domain (e.g. knowledge_gap, concept_mastery, etc.).
        title:       Short descriptive label.
        structured:  Optional structured data dict.
        summary:     Natural language summary.
        tags:        Optional list of tags.
        confidence:  Confidence score 0.0–1.0 (default 0.8).
    """
    _require_scope("mcp:memory:write")
    return _service().create_record(
        domain=domain,
        schema_type=schema_type,
        source="mcp",
        title=title,
        structured=structured or {},
        summary=summary,
        tags=tags or [],
        confidence=confidence,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    load_dotenv(".env")
    parser = argparse.ArgumentParser(description="Study Intelligence MCP Server (HTTP/SSE)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args(argv)

    oauth_store_path = os.getenv("PMW_OAUTH_TOKEN_DB_PATH", "./oauth_tokens.json")
    oauth_store = OAuthStore(oauth_store_path)

    app = mcp.sse_app()
    app.add_middleware(BearerAuthMiddleware, oauth_store=oauth_store)

    print(f"Study Intelligence MCP server running at http://{args.host}:{args.port}/sse")
    print("Requires: Authorization: Bearer <token>")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
