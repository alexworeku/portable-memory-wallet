"""
Application runtime — wires together DB, config, and shared services.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from backend import db


@dataclass
class AppRuntime:
    learner_id: str
    owner_user_id: str
    postgres_dsn: str
    canvas_base_url: str
    canvas_token: str
    openai_api_key: str
    mcp_auth_token: str


_runtime: AppRuntime | None = None


def get_runtime() -> AppRuntime:
    assert _runtime is not None, "Runtime not initialized"
    return _runtime


def build_runtime_from_env() -> AppRuntime:
    global _runtime

    dsn = os.getenv("PMW_POSTGRES_DSN", "postgresql://localhost:5432/postgres")

    _runtime = AppRuntime(
        learner_id=os.getenv("LEARNER_ID", "asu_demo_user_001"),
        owner_user_id=os.getenv("PMW_OWNER_USER_ID", "demo.learner"),
        postgres_dsn=dsn,
        canvas_base_url=os.getenv("CANVAS_BASE_URL", ""),
        canvas_token=os.getenv("CANVAS_TOKEN", ""),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        mcp_auth_token=os.getenv("MCP_AUTH_TOKEN", ""),
    )

    db.init_pool(dsn)
    db.ensure_schema()

    _seed_default_grant()

    return _runtime


def _seed_default_grant() -> None:
    """Ensure default connected app grants exist."""
    from backend.grant_store import upsert_grant
    user_id = get_runtime().owner_user_id
    upsert_grant(
        user_id=user_id,
        client_id="ask_anything",
        app_name="Ask Anything",
        scopes=["mcp:memory:read", "mcp:memory:write", "mcp:resources:read", "mcp:performance:read"],
        enabled=True,
    )
    upsert_grant(
        user_id=user_id,
        client_id="claude_desktop",
        app_name="Claude",
        scopes=["mcp:memory:read", "mcp:memory:write"],
        enabled=True,
    )
