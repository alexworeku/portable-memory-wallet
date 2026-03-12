from __future__ import annotations

import os
from typing import Any

from backend.cedar_auth import CedarAuthorizer
from backend.grant_store import IntegrationGrantStore
from backend.postgres_store import PMWPostgresStore
from backend.wallet import PMWWalletService
from backend.s3_store import S3StyleBucketStore
from backend.utils import load_dotenv


def build_wallet_service_from_env() -> tuple[PMWWalletService, dict[str, Any]]:
    load_dotenv(".env")

    learner_id = os.getenv("LEARNER_ID", "asu_demo_user_001")
    owner_user_id = os.getenv("PMW_OWNER_USER_ID", "demo.learner")
    memory_bucket_root = os.getenv("MEMORY_BUCKET_ROOT", "./memory_buckets")
    grant_db_path = os.getenv("DEMO_AUTH_GRANT_DB_PATH", "./demo_integration_grants.json")
    postgres_dsn = os.getenv("PMW_POSTGRES_DSN", "postgresql://localhost:5432/postgres")
    use_postgres = os.getenv("PMW_USE_POSTGRES", "1").strip().lower() not in {"0", "false", "no"}

    cedar_authorizer = CedarAuthorizer()
    object_store = S3StyleBucketStore(memory_bucket_root, authorizer=cedar_authorizer)
    grant_store = IntegrationGrantStore(grant_db_path)

    relational_store: PMWPostgresStore | None = None
    if use_postgres:
        relational_store = PMWPostgresStore(postgres_dsn)
        relational_store.ensure_schema()
        if not relational_store.list_buckets(learner_id=learner_id):
            relational_store.seed_default_buckets(learner_id=learner_id)

    wallet_service = PMWWalletService(
        learner_id=learner_id,
        owner_user_id=owner_user_id,
        principal="learner",
        object_store=object_store,
        cedar_authorizer=cedar_authorizer,
        grant_store=grant_store,
        relational_store=relational_store,
    )

    return wallet_service, {
        "learner_id": learner_id,
        "owner_user_id": owner_user_id,
        "memory_bucket_root": memory_bucket_root,
        "grant_db_path": grant_db_path,
        "postgres_dsn": postgres_dsn,
        "use_postgres": use_postgres,
    }
