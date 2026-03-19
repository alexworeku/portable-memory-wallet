from __future__ import annotations

import os
from dataclasses import dataclass

from backend.store import MemoryStore
from backend.service import MemoryService
from backend.context_service import ContextService
from backend.grant_store import IntegrationGrantStore
from backend.utils import load_dotenv


@dataclass
class AppRuntime:
    memory_store: MemoryStore
    memory_service: MemoryService
    context_service: ContextService
    grant_store: IntegrationGrantStore
    learner_id: str
    owner_user_id: str
    postgres_dsn: str


def build_runtime_from_env() -> AppRuntime:
    load_dotenv(".env")

    learner_id    = os.getenv("LEARNER_ID", "asu_demo_user_001")
    owner_user_id = os.getenv("PMW_OWNER_USER_ID", "demo.learner")
    grant_db_path = os.getenv("DEMO_AUTH_GRANT_DB_PATH", "./demo_integration_grants.json")
    postgres_dsn  = os.getenv("PMW_POSTGRES_DSN", "postgresql://localhost:5432/postgres")

    store   = MemoryStore(postgres_dsn)
    store.ensure_schema()

    service         = MemoryService(store=store, learner_id=learner_id)
    context_service = ContextService(service=service)
    grant_store     = IntegrationGrantStore(grant_db_path)

    # Seed AI Assistant grant if not already present
    if not grant_store.get(user_id=owner_user_id, client_id="ai-assistant"):
        grant_store.upsert(
            user_id=owner_user_id,
            client_id="ai-assistant",
            scopes=["mcp:memory:read", "mcp:memory:write"],
        )

    return AppRuntime(
        memory_store=store,
        memory_service=service,
        context_service=context_service,
        grant_store=grant_store,
        learner_id=learner_id,
        owner_user_id=owner_user_id,
        postgres_dsn=postgres_dsn,
    )


# ---------------------------------------------------------------------------
# Legacy shim — mcp_server.py still imports build_wallet_service_from_env
# Keep this so mcp_server.py doesn't crash if it's still used
# ---------------------------------------------------------------------------

def build_wallet_service_from_env():
    """
    Legacy compatibility shim.
    Returns (None, runtime_dict) so old callers don't crash at import time.
    The MCP server will be updated separately to use the new MemoryService API.
    """
    load_dotenv(".env")
    learner_id    = os.getenv("LEARNER_ID", "asu_demo_user_001")
    owner_user_id = os.getenv("PMW_OWNER_USER_ID", "demo.learner")
    grant_db_path = os.getenv("DEMO_AUTH_GRANT_DB_PATH", "./demo_integration_grants.json")
    postgres_dsn  = os.getenv("PMW_POSTGRES_DSN", "postgresql://localhost:5432/postgres")
    runtime = build_runtime_from_env()
    return None, {
        "learner_id":    learner_id,
        "owner_user_id": owner_user_id,
        "grant_db_path": grant_db_path,
        "postgres_dsn":  postgres_dsn,
        "runtime":       runtime,
    }
