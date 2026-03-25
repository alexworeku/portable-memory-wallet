"""
PostgreSQL-backed integration grant store.
Replaces the old JSON file approach.
"""
from __future__ import annotations

import json
from typing import Any

from backend import db


def upsert_grant(
    *,
    user_id: str,
    client_id: str,
    app_name: str | None = None,
    scopes: list[str] | None = None,
    app_access_profile: dict | None = None,
    cedar_permissions: dict | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    db.execute(
        """
        INSERT INTO integration_grants
            (user_id, client_id, app_name, scopes, app_access_profile, cedar_permissions, enabled)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (client_id) DO UPDATE SET
            app_name            = EXCLUDED.app_name,
            scopes              = EXCLUDED.scopes,
            app_access_profile  = EXCLUDED.app_access_profile,
            cedar_permissions   = EXCLUDED.cedar_permissions,
            enabled             = EXCLUDED.enabled,
            updated_at          = now()
        """,
        (
            user_id,
            client_id,
            app_name,
            scopes or [],
            json.dumps(app_access_profile or {}),
            json.dumps(cedar_permissions or {}),
            enabled,
        ),
    )
    return get_grant(client_id=client_id)  # type: ignore[return-value]


def get_grant(*, client_id: str) -> dict[str, Any] | None:
    return db.query_one(
        "SELECT * FROM integration_grants WHERE client_id = %s",
        (client_id,),
    )


def list_grants(*, user_id: str) -> list[dict[str, Any]]:
    return db.query(
        "SELECT * FROM integration_grants WHERE user_id = %s ORDER BY created_at",
        (user_id,),
    )


def update_grant(*, client_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {"enabled", "cedar_permissions", "access_expires_at", "app_access_profile", "app_name"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return get_grant(client_id=client_id)

    set_clauses = []
    params: list[Any] = []
    for k, v in updates.items():
        if isinstance(v, dict):
            set_clauses.append(f"{k} = %s::jsonb")
            params.append(json.dumps(v))
        else:
            set_clauses.append(f"{k} = %s")
            params.append(v)
    set_clauses.append("updated_at = now()")
    params.append(client_id)

    db.execute(
        f"UPDATE integration_grants SET {', '.join(set_clauses)} WHERE client_id = %s",
        tuple(params),
    )
    return get_grant(client_id=client_id)


def revoke_grant(*, client_id: str) -> bool:
    row = get_grant(client_id=client_id)
    if not row:
        return False
    db.execute("DELETE FROM integration_grants WHERE client_id = %s", (client_id,))
    return True


def record_access(*, client_id: str) -> None:
    db.execute(
        "UPDATE integration_grants SET last_memory_access_at = now() WHERE client_id = %s",
        (client_id,),
    )
