from __future__ import annotations

import os
from typing import Any

from backend.cedar_auth import CedarAuthorizer
from backend.grant_store import IntegrationGrantStore
from backend.postgres_store import PMWPostgresStore
from backend.wallet import PMWWalletService
from backend.utils import load_dotenv


def build_wallet_service_from_env() -> tuple[PMWWalletService, dict[str, Any]]:
    load_dotenv(".env")

    learner_id = os.getenv("LEARNER_ID", "asu_demo_user_001")
    owner_user_id = os.getenv("PMW_OWNER_USER_ID", "demo.learner")
    grant_db_path = os.getenv("DEMO_AUTH_GRANT_DB_PATH", "./demo_integration_grants.json")
    postgres_dsn = os.getenv("PMW_POSTGRES_DSN", "postgresql://localhost:5432/postgres")

    cedar_authorizer = CedarAuthorizer()
    grant_store = IntegrationGrantStore(grant_db_path)

    relational_store = PMWPostgresStore(postgres_dsn)
    relational_store.ensure_schema()
    if not relational_store.list_buckets(learner_id=learner_id):
        relational_store.seed_default_buckets(learner_id=learner_id)

    # Seed Canvas LMS as a connected app if not already present
    if not grant_store.get(user_id=owner_user_id, client_id="canvas-lms"):
        grant_store.upsert(
            user_id=owner_user_id,
            client_id="canvas-lms",
            scopes=["mcp:memory:read", "mcp:memory:write"],
        )

    # Seed the AI chat assistant as a connected app if not already present
    if not grant_store.get(user_id=owner_user_id, client_id="pmw-chat-ui"):
        grant_store.upsert(
            user_id=owner_user_id,
            client_id="pmw-chat-ui",
            scopes=["mcp:memory:read", "mcp:memory:write"],
        )

    wallet_service = PMWWalletService(
        learner_id=learner_id,
        owner_user_id=owner_user_id,
        principal="learner",
        relational_store=relational_store,
        cedar_authorizer=cedar_authorizer,
        grant_store=grant_store,
    )

    return wallet_service, {
        "learner_id": learner_id,
        "owner_user_id": owner_user_id,
        "grant_db_path": grant_db_path,
        "postgres_dsn": postgres_dsn,
    }
