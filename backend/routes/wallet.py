"""
FastAPI router for connected apps / integration grants.
Prefix: /api
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from backend import grant_store
from backend.models import UpdateGrant
from backend.runtime import get_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["wallet"])


def _owner_user_id() -> str:
    return get_runtime().owner_user_id


def _serialize_grant(row: dict[str, Any]) -> dict[str, Any]:
    """Normalise a DB grant row for API responses."""
    result = dict(row)
    for k, v in result.items():
        if hasattr(v, "isoformat"):
            result[k] = v.isoformat()
        elif hasattr(v, "hex"):  # UUID
            result[k] = str(v)
    return result


# ---------------------------------------------------------------------------
# GET /wallet/apps
# ---------------------------------------------------------------------------

@router.get("/wallet/apps")
def list_apps() -> dict[str, Any]:
    owner_id = _owner_user_id()
    grants = grant_store.list_grants(user_id=owner_id)
    return {"apps": [_serialize_grant(g) for g in grants]}


# ---------------------------------------------------------------------------
# GET /wallet/apps/{client_id}
# ---------------------------------------------------------------------------

@router.get("/wallet/apps/{client_id}")
def get_app(client_id: str) -> dict[str, Any]:
    grant = grant_store.get_grant(client_id=client_id)
    if grant is None:
        raise HTTPException(status_code=404, detail="App not found")
    return {"app": _serialize_grant(grant)}


# ---------------------------------------------------------------------------
# PATCH /wallet/apps/{client_id}
# ---------------------------------------------------------------------------

@router.patch("/wallet/apps/{client_id}")
def update_app(client_id: str, body: UpdateGrant) -> dict[str, Any]:
    existing = grant_store.get_grant(client_id=client_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="App not found")

    update_kwargs: dict[str, Any] = {}
    if body.enabled is not None:
        update_kwargs["enabled"] = body.enabled
    if body.cedar_permissions is not None:
        update_kwargs["cedar_permissions"] = body.cedar_permissions
    if body.access_expires_at is not None:
        update_kwargs["access_expires_at"] = body.access_expires_at.isoformat()
    if body.app_access_profile is not None:
        update_kwargs["app_access_profile"] = body.app_access_profile

    updated = grant_store.update_grant(client_id=client_id, **update_kwargs)
    if updated is None:
        raise HTTPException(status_code=500, detail="Update failed")
    return {"app": _serialize_grant(updated)}


# ---------------------------------------------------------------------------
# DELETE /wallet/apps/{client_id}
# ---------------------------------------------------------------------------

@router.delete("/wallet/apps/{client_id}")
def revoke_app(client_id: str) -> dict[str, Any]:
    revoked = grant_store.revoke_grant(client_id=client_id)
    if not revoked:
        raise HTTPException(status_code=404, detail="App not found")
    return {"ok": True}
